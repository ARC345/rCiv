# M1 — Claims Platform

**Goal:** Rebuild the platform around claims as the only knowledge unit. No paper storage. Conflict detection. Constitutional claims. Clean foundation for everything above it.

**Status:** Complete (replaces old M1/M2.5 — paper-centric code removed, rebuilt around canonical claims)

---

## Scope

> Implemented per `docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md` — claims are canonical (one node per meaning); sources attach many-to-one; dedup is an LLM equivalence verdict, logged in `claim_merges` and reversible.

**In:**
- Claims as the only stored knowledge unit (text + source ref + confidence score + tags)
- Source references always required (URL / DOI / agent ID)
- CRUD API: `POST /claims`, `GET /claims`, `GET /claims/{id}` (no delete — claims are permanent, only superseded or tagged)
- Challenge endpoint: `POST /claims/{id}/challenge`
- Confidence scoring on claims
- Epistemic tags: `[preliminary]`, `[verified]`, `[conflicting]`, `[constitutional]`, `[legacy]`
- Conflict detection: RAG similarity + LLM stance check → auto-tag `[conflicting]`
- Constitutional claims: `[constitutional]` tag, `SUPERSEDES` edge for amendments, human-admin write only
- Claim relationships: `SUPPORTS`, `CONTRADICTS`, `SUPERSEDES`, `CITES`
- Event/webhook layer: `claim.created`, `claim.resolved`, `claim.merged`, `claim.challenged`, `claim.conflict_detected`, `claim.tag_changed`, `claim.superseded`
- PostgreSQL: claims table, jobs table, api_keys table
- Graphiti + Neo4j: claim nodes, relationship edges, hybrid search

**Out:**
- Paper storage of any kind
- Court / formal dispute resolution
- Agent system
- Frontend
- Auth (stubs only — `# TODO: auth` on protected endpoints)
- Full permission model

---

## Tasks

- [x] **T1** — Design claims schema (PostgreSQL + Graphiti node model). Schema: `sources` table (id, url, source_type, title) + `claims` table (id, text, source_id FK, claim_type, confidence, tags). Agent identity uses `agent://` URI scheme in `sources.url`. See design spec for full DDL.
- [x] **T2** — Write failing tests for claims CRUD
- [x] **T3** — Implement `POST /claims` — validate source ref present, store in PostgreSQL + Graphiti, enqueue conflict detection job
- [x] **T4** — Implement `GET /claims`, `GET /claims/{id}` — filtering by tag, confidence range, source type
- [x] **T5** — Implement `POST /claims/{id}/challenge` — re-enqueues conflict detection job, returns job id. No confidence drop in M1 (scoring is stubbed).
- [x] **T6** — Implement conflict detection worker — RAG search via Graphiti + LLM stance check → tag `[conflicting]` on both claims if conflict found
- [x] **T7** — Stub `update_claim_confidence()` with `NotImplementedError`. Document thresholds in comments: `verified ≥ 0.85`, `disputed ≤ 0.30`, `preliminary` in between. Full model deferred to beta.
- [x] **T8** — Implement constitutional claims — `[constitutional]` tag, write restricted to admin role (stub), `SUPERSEDES` edge on amendment
- [x] **T9** — Event/webhook layer — emit events on claim state changes
- [x] **T10** — Integration tests: full claim lifecycle (submit → conflict detection → tag update → challenge → re-score)
- [x] **T11** — Remove all paper-centric code from old implementation

---

## Definition of Done

- A claim with a source ref can be submitted, stored, retrieved, and challenged via API
- Two conflicting claims are automatically detected and tagged `[conflicting]`
- Constitutional claims are tagged `[constitutional]` and carry a `SUPERSEDES` edge on amendment; admin-only write is enforced in M3 (auth deferred)
- All old paper-centric endpoints and models removed
- Integration tests passing

---

## Dependencies

None — this is the foundation.
