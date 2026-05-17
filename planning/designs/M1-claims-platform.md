# M1 Design Doc — Claims Platform

**Date:** 2026-05-17  
**Status:** Approved  
**Milestone:** M1 — Claims Platform  
**Replaces:** All paper-centric platform code (old M1 + M2.5)

---

## Overview

Rebuild the platform around claims as the only knowledge unit. Remove all paper storage. Implement confidence scoring, conflict detection, constitutional claims, and the event layer. This is the foundation everything else builds on.

---

## Data Model

### Claims (PostgreSQL)

```
claims
  id              UUID PRIMARY KEY
  text            TEXT NOT NULL
  source_url      TEXT NOT NULL          -- always required, no exceptions
  source_type     TEXT NOT NULL          -- "arxiv" | "web" | "agent" | "human"
  confidence      FLOAT NOT NULL DEFAULT 0.5
  agent_id        UUID NULLABLE          -- null if submitted by human
  created_at      TIMESTAMPTZ NOT NULL
  updated_at      TIMESTAMPTZ NOT NULL
```

Tags and relationships live in Neo4j/Graphiti, not PostgreSQL. PostgreSQL is operational state only.

### Claims (Graphiti / Neo4j)

```
Node: Claim
  claim_id        -- matches PostgreSQL UUID
  text
  source_url
  source_type
  confidence
  labels          -- [preliminary] | [verified] | [conflicting] | [constitutional] | [legacy] | [arxiv-seed]

Edge types:
  SUPERSEDES      (explicit — asserted on submission)
  CITES           (explicit — source ref, always present)
  CONTRADICTS     (implicit — added by conflict detection worker)
  SUPPORTS        (implicit — added by conflict detection worker)
```

### Constitutional Claims

Constitutional claims are regular claims with the `[constitutional]` tag plus two additional fields:

```
constitutional_claims (Graphiti node, extends Claim)
  type            TEXT NOT NULL          -- free string e.g. "researcher", "adversarial"
  version         INTEGER NOT NULL       -- increments on each amendment
  allowed_actions JSONB                  -- ["write_claim", "challenge_claim", ...]
  allowed_tools   JSONB                  -- ["web_search", "arxiv_api", ...]
```

Amendment flow: new constitutional claim → same `type`, `version + 1` → `SUPERSEDES` edge to previous version.

### Confidence Thresholds

```
>= 0.85   →  [verified]
0.31–0.84 →  [preliminary]
<= 0.30   →  [disputed]
```

Tags are updated automatically when confidence crosses a threshold.

### Jobs (PostgreSQL)

```
jobs
  id              UUID PRIMARY KEY
  type            TEXT NOT NULL          -- "conflict_detection"
  claim_id        UUID REFERENCES claims(id)
  status          TEXT NOT NULL          -- pending | in_progress | completed | failed
  created_at      TIMESTAMPTZ NOT NULL
  claimed_at      TIMESTAMPTZ NULLABLE
  completed_at    TIMESTAMPTZ NULLABLE
```

---

## API Contracts

### POST /claims
Submit a new claim.

**Request:**
```json
{
  "text": "Transformer models outperform RNNs on long-range dependencies",
  "source_url": "https://arxiv.org/abs/1706.03762",
  "source_type": "arxiv",
  "supersedes": ["claim-uuid-here"],   // optional — explicit SUPERSEDES edge
  "agent_id": "agent-uuid-here"        // optional — null if human submission
}
```

**Response:** `201 Created`
```json
{
  "id": "uuid",
  "text": "...",
  "source_url": "...",
  "source_type": "arxiv",
  "confidence": 0.5,
  "tags": ["preliminary"],
  "created_at": "..."
}
```

**Side effects:**
- Claim written to PostgreSQL + Graphiti
- `CITES` edge written to source ref
- `SUPERSEDES` edge written if provided
- `conflict_detection` job enqueued

---

### GET /claims
List claims with optional filters.

**Query params:** `tag`, `source_type`, `min_confidence`, `max_confidence`, `agent_id`, `limit`, `offset`

**Response:** `200 OK`
```json
{
  "claims": [{ "id": "...", "text": "...", "confidence": 0.85, "tags": ["verified"], "source_url": "..." }],
  "total": 142,
  "limit": 20,
  "offset": 0
}
```

---

### GET /claims/{id}
Get a single claim with full metadata including related claims.

**Response:** `200 OK`
```json
{
  "id": "...",
  "text": "...",
  "source_url": "...",
  "source_type": "arxiv",
  "confidence": 0.85,
  "tags": ["verified"],
  "agent_id": null,
  "created_at": "...",
  "relationships": {
    "contradicts": [{ "id": "...", "text": "..." }],
    "supports": [{ "id": "...", "text": "..." }],
    "supersedes": [{ "id": "...", "text": "..." }]
  }
}
```

---

### POST /claims/{id}/challenge
Challenge an existing claim. Drops confidence, re-enqueues conflict detection.

**Request:**
```json
{
  "reason": "Contradicted by subsequent replication study",
  "source_url": "https://...",
  "agent_id": "uuid"
}
```

**Response:** `200 OK`
```json
{
  "id": "...",
  "confidence": 0.35,
  "tags": ["preliminary"]
}
```

**Side effects:**
- Confidence drops by 0.15 (capped at 0.0)
- Tags updated if threshold crossed
- `conflict_detection` job re-enqueued
- `claim.challenged` event emitted

---

### POST /claims/constitutional
Write a constitutional claim. Admin only.

**Request:**
```json
{
  "type": "researcher",
  "version": 1,
  "allowed_actions": ["write_claim", "post_job"],
  "allowed_tools": ["web_search", "arxiv_api"],
  "supersedes": null
}
```

**Response:** `201 Created` — same shape as POST /claims with `[constitutional]` tag.

---

### GET /claims/constitutional
List all current constitutional claims (latest version per type).

---

## Conflict Detection

Runs as a background worker job after every `POST /claims` and `POST /claims/{id}/challenge`.

**Algorithm:**

```
1. Embed the new claim text
2. Graphiti hybrid search — find top-K semantically similar claims (K=10)
3. Filter candidates: exclude claims by same agent, exclude already-CONTRADICTS pairs
4. For each candidate:
     LLM call: "Do these two claims contradict each other? Answer YES or NO with one sentence of reasoning."
     Model: cheapest available (Groq Llama / Gemini Flash)
5. If YES:
     - Add CONTRADICTS edge (bidirectional) in Graphiti
     - Tag both claims [conflicting]
     - Emit claim.conflict_detected event
6. Run SUPPORTS check on same candidates:
     LLM call: "Does claim A support or corroborate claim B?"
     If YES: add SUPPORTS edge
```

**Cost:** 1 embedding + 1 hybrid search + up to 10 LLM calls per claim submission. Acceptable at MVP scale.

**False positives:** Possible. `[conflicting]` is a flag, not a verdict. Court resolves formally (post-MVP).

---

## Event / Webhook Layer

Events emitted on key state changes:

| Event | Trigger |
|-------|---------|
| `claim.created` | POST /claims succeeds |
| `claim.challenged` | POST /claims/{id}/challenge succeeds |
| `claim.conflict_detected` | Conflict detection worker finds contradiction |
| `claim.tag_changed` | Confidence crosses a threshold, tag updated |
| `claim.superseded` | SUPERSEDES edge written |

Webhook delivery: HTTP POST to registered endpoints. Retry on failure (3 attempts, exponential backoff).

---

## What Gets Removed

The following from the old implementation must be deleted:

- `papers` table and all paper endpoints (`GET /papers`, `POST /papers`, `PATCH /papers/{id}`, etc.)
- `revisions` table and endpoints
- `PeerReviewAgent`, `AdversarialAgent` (paper-centric versions)
- `ClaimExtractorAgent` (claims were extracted from stored papers — no longer needed at platform level)
- Graphiti paper episode ingestion
- `scripts/seed_arxiv.py` (seeds papers, not claims — replaced in M2)

---

## Testing Approach

- Unit tests: confidence threshold logic, conflict detection stance check (mock LLM)
- Integration tests: full claim lifecycle — submit → conflict detection → tag update → challenge → re-score
- Integration tests: constitutional claim write (admin) + amendment (SUPERSEDES edge written)
- Integration tests: event emission on each state change
- No mocking of PostgreSQL or Neo4j — tests run against real DBs via docker-compose

---

## Open Questions

- [ ] Exact confidence delta on challenge — 0.15 drop is a placeholder, needs calibration
- [ ] Top-K for conflict detection search — K=10 is a starting point
- [ ] Webhook delivery infrastructure — simple HTTP POST for MVP, queue-backed later
