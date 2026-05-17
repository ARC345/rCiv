# M2 — arXiv Extraction

**Goal:** Seed the knowledge graph with real claims extracted from arXiv papers. Paper content is never stored — only claims + source references (arXiv URL / DOI).

**Status:** Not started

---

## Scope

**In:**
- Fetch papers from arXiv API by domain (e.g. cs.AI)
- Extract claims from paper abstracts + body via LLM
- Each claim stored with source ref: arXiv URL + paper title + authors + date
- Claims tagged `[arxiv-seed]`
- Idempotent by arXiv ID — re-running never duplicates
- Parameterisable: `--domain`, `--count`
- Initial target: cs.AI, 500 papers → N claims

**Out:**
- Storing paper content, abstracts, or full text
- Semantic Scholar enrichment (can add later)
- Full arXiv ingestion (post-MVP scale-up)
- Scheduled / continuous ingestion

---

## Tasks

- [ ] **T1** — Write failing tests for claim extraction from arXiv abstract
- [ ] **T2** — Implement arXiv fetcher — API query by domain, returns `{arxiv_id, title, authors, abstract, url, date}`
- [ ] **T3** — Implement claim extractor — LLM prompt: given abstract, extract atomic claims. Each claim: `{text, source_url, source_type: "arxiv"}`
- [ ] **T4** — Implement inserter — calls `POST /claims` for each extracted claim, skips if `arxiv_id` already seeded
- [ ] **T5** — Wire into pixi task: `pixi run seed --domain cs.AI --count 500`
- [ ] **T6** — Smoke test: `--count 5`, verify claims appear in graph with correct source refs and `[arxiv-seed]` tag
- [ ] **T7** — Full seed run: cs.AI, 500 papers

---

## Definition of Done

- 500 cs.AI arXiv papers processed
- Claims stored in graph with source refs pointing to arXiv URLs
- No paper content stored anywhere
- Re-running the seed script produces no duplicates
- Claims queryable via `GET /claims?tag=arxiv-seed`

---

## Dependencies

- M1 complete (`POST /claims` API exists)
