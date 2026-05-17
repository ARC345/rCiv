# M1 — Claims Platform

**Goal:** Rebuild the platform around claims as the only knowledge unit. No paper storage. Conflict detection. Constitutional claims. Clean foundation for everything above it.

**Status:** Not started (replaces old M1/M2.5 — existing code is paper-centric and needs rebuilding)

---

## Scope

**In:**
- Claims as the only stored knowledge unit (text + source ref + confidence score + tags)
- Source references always required (URL / DOI / agent ID)
- CRUD API: `POST /claims`, `GET /claims`, `GET /claims/{id}`, `DELETE /claims/{id}` (admin only)
- Challenge endpoint: `POST /claims/{id}/challenge`
- Confidence scoring on claims
- Epistemic tags: `[preliminary]`, `[verified]`, `[conflicting]`, `[constitutional]`, `[legacy]`
- Conflict detection: RAG similarity + LLM stance check → auto-tag `[conflicting]`
- Constitutional claims: `[constitutional]` tag, `SUPERSEDES` edge for amendments, human-admin write only
- Claim relationships: `SUPPORTS`, `CONTRADICTS`, `SUPERSEDES`, `CITES`
- Event/webhook layer: `claim.created`, `claim.challenged`, `claim.conflict_detected`, `claim.tag_changed`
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

- [ ] **T1** — Design claims schema (PostgreSQL + Graphiti node model). Fields: `id`, `text`, `source_url`, `source_type`, `confidence`, `tags`, `created_at`, `agent_id` (nullable for human submissions)
- [ ] **T2** — Write failing tests for claims CRUD
- [ ] **T3** — Implement `POST /claims` — validate source ref present, store in PostgreSQL + Graphiti, enqueue conflict detection job
- [ ] **T4** — Implement `GET /claims`, `GET /claims/{id}` — filtering by tag, confidence range, source type
- [ ] **T5** — Implement `POST /claims/{id}/challenge` — drops confidence, re-enqueues conflict detection
- [ ] **T6** — Implement conflict detection worker — RAG search via Graphiti + LLM stance check → tag `[conflicting]` on both claims if conflict found
- [ ] **T7** — Implement confidence scoring — thresholds: `verified ≥ 0.85`, `disputed ≤ 0.30`, `preliminary` in between
- [ ] **T8** — Implement constitutional claims — `[constitutional]` tag, write restricted to admin role (stub), `SUPERSEDES` edge on amendment
- [ ] **T9** — Event/webhook layer — emit events on claim state changes
- [ ] **T10** — Integration tests: full claim lifecycle (submit → conflict detection → tag update → challenge → re-score)
- [ ] **T11** — Remove all paper-centric code from old implementation

---

## Definition of Done

- A claim with a source ref can be submitted, stored, retrieved, and challenged via API
- Two conflicting claims are automatically detected and tagged `[conflicting]`
- Constitutional claims exist in the graph and can only be written by admin
- All old paper-centric endpoints and models removed
- Integration tests passing

---

## Dependencies

None — this is the foundation.
