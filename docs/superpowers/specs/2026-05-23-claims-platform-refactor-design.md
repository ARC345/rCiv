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

Schema-first hard cut (Option C):

1. Drop the papers table, rebuild PostgreSQL schema around claims + sources
2. Implement new API endpoints task by task
3. Remove all paper-centric code in a final cleanup commit

Old and new models are fundamentally incompatible — strangler fig doesn't apply. Feature branch stays red between T1 and T3; that's acceptable.

---

## Data Model

### PostgreSQL

**`sources`** — canonical source records, created implicitly on claim submission

```
id          UUID PK
url         TEXT NOT NULL UNIQUE
source_type TEXT CHECK ('arxiv', 'doi', 'url', 'agent')
title       TEXT (nullable)
created_at  TIMESTAMPTZ
```

**`claims`** — the only knowledge unit

```
id          UUID PK
text        TEXT NOT NULL
source_id   UUID FK → sources(id)  NOT NULL
confidence  FLOAT NOT NULL DEFAULT 0.4
tags        TEXT[] DEFAULT '{preliminary}'
created_at  TIMESTAMPTZ
updated_at  TIMESTAMPTZ
```

**`jobs`** — async work queue

```
id          UUID PK
claim_id    UUID FK → claims(id)
job_type    TEXT CHECK ('conflict_detection')
status      TEXT CHECK ('pending', 'running', 'done', 'failed')
description TEXT (nullable)
created_at  TIMESTAMPTZ
updated_at  TIMESTAMPTZ
```

**Removed:** `papers` table, `paper_id` columns everywhere, `claims_extracted` flag.

### Graphiti / Neo4j

Claim nodes only. No source nodes — sources are queryable via `attributes.source_id`.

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
| `POST` | `/claims` | Submit a claim. Requires `text`, `source_url`, `claim_type`. Creates source record if URL not seen before. Enqueues `conflict_detection` job. |
| `GET` | `/claims` | List claims. Filters: `tag`, `claim_type`, `min_confidence`, `max_confidence`, `source_id`. |
| `GET` | `/claims/{id}` | Single claim with confidence, tags, source ref. |
| `POST` | `/claims/{id}/challenge` | Re-enqueues `conflict_detection` job. Returns job id. |

No delete endpoint — claims are permanent, only superseded or tagged.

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
2. RAG search for semantically similar claim nodes (exclude same source)
3. For each result above similarity threshold (0.75): LLM stance check → `contradicts | supports | unrelated`
4. If conflict: add `CONTRADICTS` edge in Graphiti, tag both claims `[conflicting]` in PostgreSQL
5. If support: add `SUPPORTS` edge in Graphiti
6. Mark job `done`

LLM stance check: structured JSON output, cheap model (Groq/Gemini flash).

**Confidence scoring:** stub only for M1. `update_claim_confidence()` raises `NotImplementedError` — to be implemented in beta.

Tag thresholds (wired up when scoring is implemented):
- `verified` ≥ 0.85
- `preliminary` 0.31–0.84
- `disputed` ≤ 0.30

---

## Events

Same webhook delivery pattern as existing `backend/events.py`.

| Event | Fired when |
|-------|-----------|
| `claim.created` | `POST /claims` succeeds |
| `claim.challenged` | `POST /claims/{id}/challenge` succeeds |
| `claim.conflict_detected` | Worker finds a conflicting pair |
| `claim.tag_changed` | Any tag added/removed on a claim |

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
| Constitutional claims (`[constitutional]` tag, admin-only write, `SUPERSEDES` edge) | M1 T8 |
| Source nodes in Graphiti | M2 (arXiv seeding) |
| Auth enforcement | M3 |
| Court / formal dispute resolution | Post-MVP |
