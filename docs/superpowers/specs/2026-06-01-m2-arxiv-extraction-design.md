# M2 — arXiv Full-Body Extraction (Design Spec)

**Date:** 2026-06-01
**Milestone:** `planning/milestones/M2-arxiv-extraction.md`
**Status:** Implemented (T7 full seed pending) — plan: `docs/superpowers/plans/2026-06-10-m2-arxiv-ingest.md`

---

## Goal

Seed the knowledge graph with real claims extracted from **full arXiv paper bodies**, to stress-test the resolve/dedup/conflict machinery on realistic volume and duplication. This seed is **throwaway dev data** — the production seed happens at MVP release with the calibrated confidence model in place. Paper content is never stored by the Platform; only claims + canonical source references.

---

## Decisions of record (brainstorming outcomes)

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Extraction text | **Full body** (not abstract-only) | Body holds the falsifiable specifics and boundary/limitation claims; messy high-volume input is the *point* — it stress-tests `resolve`. |
| Full-text source | **ar5iv HTML** | Preserves section structure (clean chunking + reference stripping); fetch path proven by old stub; missing renders fall back to abstract-only per-paper. |
| `claim_type` | **LLM assigns inline** during extraction | Extraction and typing are one judgment; the four types are coarse enough to assign in-prompt. |
| In-paper duplicates | **Submit everything; resolver dedups** (no pre-dedup) | Letting the resolver eat the full duplicate load *is* the test; pre-dedup would mask it and is throwaway code. |
| Confidence | **Stays deferred** (`NotImplementedError`) | Seed is throwaway dev data; nothing to protect. Graph-aware confidence needs this seed's distributions to calibrate — wrong order to build now. |
| Producer boundary | **Producer-side extraction; Platform receives claims** | Agents (Labs) are the producers; they extract/vet and POST claims. Platform never receives raw bodies → *"never store content"* stays true by construction. **No `/artifacts` endpoint.** |
| Architecture slot | **Degenerate single-agent Lab** | The seed tool is one process : one artifact : trivial single-pass extraction : claims. Forward-compatible with the real Lab institution (M3/M4). See `planning/CIVILIZATION.md`. |
| Extractor location | **`ingest/` (producer-side), NOT `backend/agents/`** | The extractor is a *producer* agent; only Platform-*internal* agents (e.g. `claim_stance`) live in `backend/agents/`. HTTP is the only seam — `ingest/` does not import Platform internals. |

---

## Architecture

### Data flow

```
arXiv Atom API (cat:<domain>, max=<count>)
  → [discovery]   paper metadata {arxiv_id, title, authors, abstract, abs_url, date}
  → [idempotency] GET /sources?url=<abs_url> → claim_count > 0 ? → SKIP paper
  → [body fetch]  ar5iv HTML → section-aware plain text   (fetch fail → abstract-only)
  → [chunk]       abstract = chunk 0; each <section> = a chunk; oversized split by token budget
  → [extract]     per chunk: LLM → [{text, claim_type}]
  → [submit]      per claim: POST /claims (source_type=arxiv)
  → Platform queue → resolve.py  (ALL dedup: in-paper + cross-paper)
```

### Components

The ingester is a standalone client of the Platform (top-level `ingest/`), talking to it **only** over the public HTTP API. Each unit is independently testable.

- **`ingest/arxiv.py`** — *Discovery.* Queries the arXiv Atom API by `cat:<domain>`, paginated up to `<count>`. Returns metadata dicts `{arxiv_id, title, authors, abstract, abs_url, date}`. Owns arXiv politeness pacing (~3s between requests).
- **`ingest/body.py`** — *Body fetch + parse.* Fetches `https://ar5iv.labs.arxiv.org/html/<id>`, strips non-content (references, figures, headers, footers), preserves `<section>` boundaries. Returns `[{section_title, text}]`, or `None` (caller falls back to abstract-only).
- **`ingest/chunk.py`** — *Chunker.* Maps sections → chunks under a token budget; abstract is always its own chunk (chunk 0); oversized sections are split.
- **`ingest/extract.py`** — *Extractor.* Calls LiteLLM directly (does **not** import `backend.agents`). Prompt: "extract atomic, falsifiable claims; assign exactly one `claim_type`." Returns validated `[{text, claim_type}]`; `claim_type ∈ {empirical, methodological, conceptual, boundary}`. Drops malformed entries.
- **`ingest/client.py`** — *Platform client.* `source_already_seeded(abs_url)` via `GET /sources?url=`; `submit_claim(...)` via `POST /claims`. Health-check helper.
- **`ingest/seed.py`** — *Orchestrator + CLI* (`--domain`, `--count`). Health-checks the API, loops papers (discovery → idempotency → body → chunk → extract → submit), logs a per-run summary (papers seeded / skipped / fallback-to-abstract / failed; claims submitted).

Wire `pixi run seed -- --domain cs.AI --count 500`. **Delete the dead `scripts/ingest_papers.py`.**

The extractor runs *client-side in the seed process* (the degenerate Lab holds the artifact in-memory), then POSTs claims — exercising the real public submission path end-to-end.

### `claim_type` definitions (extractor prompt)

- **empirical** — a measured/observed result ("X achieves 41.0 BLEU on EN-FR").
- **methodological** — about method/approach ("we apply low-rank decomposition to weight updates").
- **conceptual** — a definition, framework, or idea ("attention is a content-based addressing mechanism").
- **boundary** — a limitation/condition ("only effective at 100B+ parameter scale").

---

## Platform-side changes (the only reach into `backend/`)

Two small additions to existing endpoints; nothing else in the Platform changes.

1. **Auto-derive `[arxiv-seed]` tag.** In `submit_claim` (`backend/api/claims.py`), when `source_type == "arxiv"`, append `arxiv-seed` to the claim's tags server-side. Authoritative (not client-supplied), idempotent, no new request surface. Enables `GET /claims?tag=arxiv-seed`.
2. **Source lookup by URL.** Add `GET /sources?url=<url>` (`backend/api/sources.py`) returning the matching source row + its `claim_count` (or 404 / empty). Used by the ingester for idempotency. Keeps the DB the source of truth (survives across runs) — no local manifest file.

---

## Idempotency

Keyed by arXiv paper (its canonical `abs_url`, which is unique in `sources`). Before processing a paper, the ingester calls `GET /sources?url=<abs_url>`; if a source exists with `claim_count > 0`, the paper is **skipped**. Re-running the seed produces no duplicate claims.

**Known dev limitation:** idempotency is per-source, all-or-nothing. A paper that partially failed (some chunks errored) is still marked seeded and will be skipped on re-run rather than topped up. Acceptable for throwaway dev data; logged.

---

## Error handling

| Failure | Behavior |
|---------|----------|
| ar5iv fetch fails / no render | Fall back to abstract-only (still seed headline claims); increment counter; continue. |
| LLM returns malformed/empty | Retry once; then skip *that chunk*; continue. |
| `POST /claims` fails | Log; continue. One bad claim never aborts the run. |
| arXiv API error | Exponential backoff; then abort with a clear message. |
| Partial paper (some chunks fail) | Accepted for dev; logged. Source marked seeded (see idempotency limitation). |

---

## Testing (TDD — milestone T1 first)

**Unit (mocked LLM / fixtures):**
- Extractor returns claims with valid `claim_type`s from a fixture abstract (**T1, written first, failing**).
- Chunker: section split, oversized-section split, abstract isolated as chunk 0.
- Body parser: fixture ar5iv HTML → sections, references/figures stripped.
- Idempotency: second run skips an already-seeded source.

**Smoke (T6):** `pixi run seed -- --domain cs.AI --count 5` against the running stack.
> **Guardrail (mandatory):** eyeball the resolve queue + merge logs after the 5-paper run **before** launching the 500-paper seed — catches a runaway resolver loop or a bad stance/extraction prompt while it is cheap.

**Full seed (T7):** `--domain cs.AI --count 500` only after the smoke run is verified.

---

## Definition of Done

- 500 cs.AI arXiv papers processed; claims stored with `source_type=arxiv` refs pointing to canonical arXiv URLs.
- No paper content stored anywhere in the Platform (true by construction — the Platform never receives bodies).
- Re-running the seed produces no duplicates.
- Claims queryable via `GET /claims?tag=arxiv-seed`.
- Smoke run verified before the full seed.

---

## Explicitly out of scope (deferred)

- Confidence scoring (intrinsic *and* graph-aware) — stays `NotImplementedError`.
- In-paper pre-dedup — intentionally **not** built; the resolver eats the full duplicate load (that's the test).
- `POST /artifacts` endpoint / server-side extraction — rejected; extraction is producer-side.
- The real **Lab institution** (multi-agent, persistent artifact store) — civilization work, M3/M4. The M2 seed tool is its degenerate stand-in.
- Semantic Scholar enrichment, scheduled/continuous ingestion, PDF/LaTeX sources, non-arXiv producers.
