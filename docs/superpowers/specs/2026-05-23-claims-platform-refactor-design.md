# Claims Platform Refactor — Design Spec

**Date:** 2026-05-23
**Status:** Approved — implementation pending
**Milestone:** M1 — Claims Platform

---

## Context

The existing backend is paper-centric: papers are the primary stored entity, with claims extracted as a secondary table. This contradicts the platform vision where claims are the only knowledge unit and papers are never stored — only referenced.

This refactor rebuilds the backend around claims as the sole unit. Papers are replaced by source references. All paper-centric endpoints, models, and DB schema are removed.

---

## Approach

Schema-first hard cut:

1. Drop the papers table, rebuild PostgreSQL schema around claims + sources
2. Implement new API endpoints task by task (T2–T10)
3. Remove all paper-centric code in a final cleanup commit (T11)

Old and new models are fundamentally incompatible. The feature branch goes red after T1 and stays red until T3 when the new API is wired. This is acceptable on a feature branch. The DB init tests will be deleted as part of T11 and replaced by new schema tests.

---

## Data Model

### PostgreSQL

**`sources`** — canonical source records, created implicitly on claim submission

```sql
CREATE TABLE sources (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    url         TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL CHECK (source_type IN ('arxiv', 'doi', 'url', 'agent')),
    title       TEXT,
    created_at  TIMESTAMPTZ DEFAULT NOW()
);
```

Agent-submitted claims use the `agent://` URI scheme for `url` (e.g. `agent://hospital-1`), with `source_type = 'agent'`. This satisfies the vision requirement that every claim has a source reference without adding a separate `agent_id` column.

**`claims`** — the only knowledge unit

```sql
CREATE TABLE claims (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    text        TEXT NOT NULL,
    source_id   UUID NOT NULL REFERENCES sources(id),
    claim_type  TEXT NOT NULL CHECK (claim_type IN ('empirical', 'methodological', 'conceptual', 'boundary')),
    confidence  FLOAT NOT NULL DEFAULT 0.4,
    tags        TEXT[] NOT NULL DEFAULT '{preliminary}',
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX claims_source_id_idx ON claims (source_id);
```

**`jobs`** — async work queue

```sql
CREATE TABLE jobs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id    UUID NOT NULL REFERENCES claims(id),
    job_type    TEXT NOT NULL CHECK (job_type IN ('conflict_detection')),
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    description TEXT,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX jobs_claim_id_idx ON jobs (claim_id);
```

**`api_keys`** — retained unchanged from current schema (auth enforcement deferred to M3).

**Removed:** `papers` table, `paper_id` columns everywhere, `claims_extracted` flag, old `jobs` schema.

### Graphiti / Neo4j

Claim nodes only. No source nodes for M1 — sources are queryable by filtering on `attributes.source_id` since Graphiti node attributes are queryable.

Each claim node:
- `name` = claim text
- `labels` = `["Claim", <claim_type>]`
- `attributes.source_id` = FK to PostgreSQL `sources.id`
- `attributes.confidence` = current score (denormalized for graph queries)

Edges between claims: `SUPPORTS`, `CONTRADICTS`, `SUPERSEDES`, `CITES` — populated by conflict detection worker.

---

## API

### Claims

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/claims` | Submit a claim. Body: `text`, `source_url`, `claim_type`. Creates source record if URL not seen before. Enqueues `conflict_detection` job. |
| `GET` | `/claims` | List claims. Filters: `tag`, `claim_type`, `source_type`, `min_confidence`, `max_confidence`, `source_id`. Note: `source_type` filter requires a JOIN to the `sources` table (`claims JOIN sources ON claims.source_id = sources.id WHERE sources.source_type = ?`). |
| `GET` | `/claims/{id}` | Single claim with confidence, tags, source ref. |
| `POST` | `/claims/{id}/challenge` | Re-enqueues `conflict_detection` job. Returns job id. Note: confidence penalty on challenge is not applied in M1 — scoring is stubbed. |

**No delete endpoint** — claims are permanent, only superseded or tagged. This overrides the `DELETE /claims/{id}` entry in the M1 milestone scope (which was written before this architectural decision was settled). The milestone spec (`planning/milestones/M1-claims-platform.md`) must be updated before implementation begins — three entries are superseded by this spec:
- **DELETE endpoint** — removed entirely, no delete ever
- **T1 field list** — `source_url`, `source_type`, `agent_id` directly on claims is replaced by the separate `sources` table + FK
- **T5 behavior** — "drops confidence" is not applied in M1; challenge only re-enqueues conflict detection since scoring is stubbed

### Sources

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/sources/{id}` | Source record + claim count. |

Sources are created implicitly on claim submission — no `POST /sources`.

### Query

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/query` | Hybrid search via Graphiti. Returns ranked claims with confidence scores and source refs. |

### Removed

`POST /papers`, `GET /papers`, `GET /papers/{id}` — deleted entirely.

---

## Worker & Conflict Detection

Poll-based worker, `SELECT FOR UPDATE SKIP LOCKED`. Single loop handles all job types. For M1: `conflict_detection` only.

**Conflict detection algorithm:**

1. Embed claim text via Graphiti embedder
2. RAG search for semantically similar claim nodes (exclude same `source_id`)
3. For each result above similarity threshold (0.75): LLM stance check → `contradicts | supports | unrelated`
4. If conflict: add `CONTRADICTS` edge in Graphiti, tag both claims `[conflicting]` in PostgreSQL
5. If support: add `SUPPORTS` edge in Graphiti
6. Mark job `completed`

LLM stance check: structured JSON output, cheap model (Groq/Gemini flash).

---

## Confidence Scoring

Confidence scoring is a stub for M1. `update_claim_confidence()` raises `NotImplementedError` — full model implemented in beta.

M1 milestone task T7 is therefore scoped as: **stub `update_claim_confidence()` with `NotImplementedError` and document the threshold model in comments.** Not a full implementation.

Tag thresholds (documented here for beta implementation):
- `[verified]` ≥ 0.85
- `[preliminary]` 0.31–0.84
- `[disputed]` ≤ 0.30

---

## Events

Same webhook delivery pattern as existing `backend/events.py`.

| Event | Fired when |
|-------|-----------|
| `claim.created` | `POST /claims` succeeds |
| `claim.challenged` | `POST /claims/{id}/challenge` succeeds |
| `claim.conflict_detected` | Worker finds a conflicting pair |
| `claim.tag_changed` | Any tag added/removed on a claim |
| `claim.superseded` | A `SUPERSEDES` edge is written between two claims (constitutional amendments, T8) |

---

## What's Removed

- `papers` table and all migrations referencing it
- `POST /papers`, `GET /papers`, `GET /papers/{id}` endpoints
- `backend/api/papers.py`
- `backend/agents/peer_review.py`, `backend/agents/adversarial.py` (paper-centric placeholders)
- `backend/extraction.py` (paper extraction runner)
- `backend/verification.py` (paper verification runner)
- All tests referencing papers as the knowledge unit

---

## What's Deferred

| Item | When |
|------|------|
| Confidence scoring model | Beta |
| Source nodes in Graphiti | M2 (arXiv seeding) |
| Auth enforcement | M3 |
| Court / formal dispute resolution | Post-MVP |

Note: Constitutional claims (T8) and the full claim lifecycle integration tests (T10) are in-scope M1 tasks, not deferred — they appear in the milestone task list.
