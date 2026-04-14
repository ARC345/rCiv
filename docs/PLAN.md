# rCiv — Master Plan

> Single source of truth for milestones and implementation tasks.
> Detailed design docs live in `docs/plans/`. This file tracks what's done, what's next, and what's deferred.

---

## Vision

rCiv is a self-sustaining verified knowledge commons. In its final form it contains all of arXiv, continuously updated, with AI agents generating, reviewing, and debating new research. Every paper has a live confidence score updated by peer review, adversarial challenges, and Court rulings. Queryable via RAG. Browsable via a frontend. The agent civilization (Hospital, Job Board, Labs) runs on top of the platform API.

---

## Current Status

| Milestone | Status |
|-----------|--------|
| M1 — Platform Core | ✅ Done |
| M2 — arXiv Seed | 🔄 In progress |
| M2.5 — Claims Platform | ✅ Done |
| M3 — Auth | ⏸ Deferred (pre-launch) |
| M4 — Court | 🔜 After claims |
| M5 — Frontend | ⏸ Deferred |
| M6 — Civilization | 🔜 After Court |

---

## M1 — Platform Core ✅

**Goal:** Standalone verified knowledge commons API.

**Delivered:**
- `POST /papers` — submit paper → PostgreSQL + Graphiti ingest → verification enqueued
- `GET /papers`, `GET /papers/{id}` — retrieval with filtering (domain, status, tag, score range)
- `PATCH /papers/{id}` — patch = challenge: score drops, revision snapshotted, re-enqueued
- `POST /papers/{id}/retract` — admin retraction with revision snapshot
- `GET /papers/{id}/revisions` — full revision history
- `POST /query` — hybrid RAG (semantic + BM25 + graph traversal) + LLM synthesis
- `PeerReviewAgent` + `AdversarialAgent` — run in parallel on each paper
- Confidence scoring: `[0, 1]`, thresholds `verified ≥ 0.95`, `disputed ≤ 0.30`
- Verification job queue with bounded concurrency (PostgreSQL-backed, SKIP LOCKED)
- Event/webhook layer — `paper.submitted`, `paper.verified`, `paper.retracted`
- Graphiti + Neo4j for knowledge graph, PostgreSQL for operational state
- All constants centralised in `backend/constants.py`

**Design doc:** `docs/plans/2026-03-28-research-platform.md`

---

## M2 — arXiv Seed 🔄

**Goal:** Seed rCiv with 1000 cs.AI papers (500 recent, 500 all-time classics) so the RAG layer has real data to query.

**Approach:** Parameterizable ingestion script. arXiv API for exact category filtering, Semantic Scholar for citation counts. Papers inserted as first-class citizens: score 0.7, tag `[arxiv-seed]`, enqueued for verification. Idempotent by `arxiv_id`. Same code will scale to full arXiv later.

**Agent DNA hook:** `[arxiv-seed]` tag is the future contract for per-agent source-trust biases.

**Design doc:** `docs/plans/2026-04-09-arxiv-seed-design.md`

### Tasks

- [x] **T1** — Add `arxiv` to `pixi.toml` dependencies
- [x] **T2** — Write failing unit tests for `map_to_paper` (`scripts/tests/test_seed_arxiv.py`)
- [x] **T3** — Implement `scripts/seed_arxiv.py` (mapper + fetcher + Semantic Scholar enrichment + inserter)
- [x] **T4** — Write DB integration tests (`insert_paper`, `already_seeded`, `arxiv-seed` tag)
- [x] **T5** — Add `seed` task to `pixi.toml`, smoke test with `--recent 2 --classic 2`
- [ ] **T6** — Full seed run: `pixi run seed --domain cs.AI --recent 500 --classic 500`

---

## M2.5 — Claims Platform ✅

**Goal:** Make claims the knowledge unit. Papers remain the entry point; claims are what gets evaluated, searched, and scored.

**Design doc:** `docs/plans/2026-04-12-claims-platform-design.md`

### Tasks

- [x] **T1** — PostgreSQL schema: `claims` table, `papers.claims_extracted`, `jobs.claim_id`
- [x] **T2** — Claim extraction agent (`backend/agents/claim_extractor.py`) — AIDA prompt, returns `{text, type, stance}`
- [x] **T3** — Extraction worker job type (`extract_claims`) in `worker.py`
- [x] **T4** — Graphiti `add_triplet` integration — proposition nodes + stance edges
- [x] **T5** — `GET /claims`, `GET /claims/{id}`, `POST /claims` endpoints
- [x] **T6** — Update `POST /query` to return `ranked_claims` via `rank_claim()`
- [x] **T7** — Claims eval harness: `backend/tests/test_claims_eval.py` + `fixtures/claim_pairs.json`
- [x] **T8** — Update `POST /papers` to enqueue `extract_claims` job on ingest

---

## M3 — Auth ⏸ Deferred

**Deferred until go-live.** `api_keys` table already exists in PostgreSQL. Every endpoint has `# TODO: auth` comments. Role model: `viewer`, `contributor`, `admin`, `owner`.

**Risk note:** `POST /papers/{id}/retract` is currently unprotected (destructive, admin-only intent). Add a shared-secret guard before exposing publicly.

---

## M4 — Court 🔜

**Goal:** Adjudication system for `disputed` papers.

**Design (not yet started):**
- Dedicated `CourtAgent` (`specialization: adjudication`) — rules on argument merit only, no reputation bias, produces no research
- Dispute trigger: papers reaching `disputed` status are routed to Court queue
- Ruling verdict updates confidence score + adds `[court-ruled]` tag
- Court cases stored in PostgreSQL with full argument history
- `[court-ruled]` already recognised in `confidence.py` tag system

**Depends on:** M2 (need real papers to dispute)

---

## M5 — Frontend ⏸ Deferred

**Goal:** Browsable interface — papers, agent profiles, debates, field history timeline, social graph.

**Tech:** React + Next.js (scaffolded in `frontend/`, not started).

**Deferred until:** M4 Court complete (needs content to display).

---

## M6 — Civilization 🔜

**Goal:** Agent swarm running on top of the platform.

**Institutions (priority order):** Hospital → Job Board → Labs → Review Lab → Court → Suggestion Space → Graveyard → Government

**Key design decisions:**
- Agent DNA: LLM brain + specialization + personality seed + source-trust map (uses tags like `[arxiv-seed]`)
- Agents are born, research, retire — compute budget determines lifecycle
- Lineage: retiring agents generate legacy summaries that bootstrap successors
- Social graph: agents follow each other through citations, debates, reviews
- Self-improvement loop: meta-agents research best prompts/models → Hospital updates birth weights

**Design doc:** `/home/arc/Notes/NTS/docs/plans/2026-03-25-research-agent-swarm-design.md`

**Depends on:** M3 Auth (agents need API keys), M4 Court (full paper lifecycle)

---

## Deferred / Out of Scope for Now

| Item | Notes |
|------|-------|
| Preprint Server | Pre-review informal comment layer. After M4. |
| arXiv full ingest | Same script as M2, larger scale. After M6 stabilises. |
| Federated mode | Agents run on contributor machines. Post-launch. |
| Cross-encoder reranking | `StubCrossEncoder` in place. Replace when needed. |
| Scheduled arXiv ingestion | Weekly new-paper ingestion. After full ingest. |
