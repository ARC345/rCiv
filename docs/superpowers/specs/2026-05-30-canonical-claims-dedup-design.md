# Canonical Claims & Source-Aware Deduplication — Design Spec

**Date:** 2026-05-30
**Status:** Approved — implementation pending
**Milestone:** M1 — Claims Platform
**Supersedes:** the node model, deduplication, and conflict-detection sections of `docs/superpowers/specs/2026-05-23-claims-platform-refactor-design.md` (the rest of that spec — sources table, auth deferral, removed paper code — still stands).

---

## Context

The M1 refactor (2026-05-23) makes claims the only knowledge unit, with a single `source_id` FK on each claim and graph nodes created inline on `POST /claims` via Graphiti's `add_triplet` name-embedding entity resolution.

Two problems surfaced in review:

1. **Silent embedding dedup loses the corroboration signal.** Graphiti's `add_triplet` merges semantically-similar nodes by an opaque cosine threshold tuned for general entities, not scientific claims. The same claim arriving from two independent sources should be the *strongest* evidence the confidence model has — but embedding dedup collapses them into one node keyed to the first writer's `source_id`, discarding the second source's provenance and making corroboration invisible. It also breaks the `SUPPORTS`-on-corroboration half of ADR-006/007, and silently turns the PostgreSQL↔graph join many-to-one.

2. **No audit of *why* a merge happened.** A cosine score is not a justification — `"attention is O(n²)"` and `"attention is O(n log n)"` embed close but mean opposite things. There is no record, and no way to reverse a wrong merge.

The desired model (confirmed with the product owner): **a claim is one string that means one thing → one canonical node.** The same meaning from multiple sources attaches additional source references and *strengthens* the claim rather than duplicating it. Merges are decided by an inspectable LLM equivalence check, logged, and reversible.

---

## Decision Summary

- `claims` becomes the **canonical** knowledge unit: one row, one meaning, one graph node.
- Sources attach **many-to-one** via a `claim_sources` join. Provenance is never lost.
- Identity is resolved by **embedding retrieval → LLM equivalence confirmation**, logged to `claim_merges` (auditable, reversible).
- Resolution is **asynchronous**: `POST` stores a pending claim and returns fast; the worker resolves identity and creates the graph node **only after** the decision (so there is never a transient duplicate node to delete).
- A merged claim becomes a **tombstone** (`status = 'merged'`) pointing at its canonical, honoring "nothing is deleted, only superseded or tagged."

---

## Data Model

### PostgreSQL

`sources` — unchanged from the 2026-05-23 spec (id, url UNIQUE, source_type, title, created_at; `agent://` URI scheme for agent-authored claims).

**`claims`** — canonical knowledge unit (one row per distinct meaning)

```sql
CREATE TABLE claims (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    text               TEXT NOT NULL,
    claim_type         TEXT NOT NULL CHECK (claim_type IN
                           ('empirical', 'methodological', 'conceptual', 'boundary')),
    confidence         FLOAT NOT NULL DEFAULT 0.4,
    tags               TEXT[] NOT NULL DEFAULT '{preliminary}',
    status             TEXT NOT NULL DEFAULT 'pending'
                           CHECK (status IN ('pending', 'resolved', 'merged')),
    graphiti_node_uuid TEXT,         -- NULL ⇔ not yet resolved; the worker's node-existence check
    supersedes_id      UUID REFERENCES claims(id),  -- constitutional amendments; non-NULL ⇒
                                                    -- skip equivalence merge, write SUPERSEDES edge
    created_at         TIMESTAMPTZ DEFAULT NOW(),
    updated_at         TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX claims_status_idx ON claims (status);
```

The single `source_id` FK from the 2026-05-23 spec is **removed** — provenance moves to `claim_sources`. `confidence` is set per claim_type by the application (the column default is a fallback only).

**`claim_sources`** — many-to-one provenance (many sources → one canonical claim)

```sql
CREATE TABLE claim_sources (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id       UUID NOT NULL REFERENCES claims(id),
    source_id      UUID NOT NULL REFERENCES sources(id),
    submitted_text TEXT NOT NULL,   -- exactly what THIS source asserted, preserved
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (claim_id, source_id)
);
CREATE INDEX claim_sources_claim_id_idx  ON claim_sources (claim_id);
CREATE INDEX claim_sources_source_id_idx ON claim_sources (source_id);
```

`submitted_text` preserves the source's exact wording even when it differs slightly from the canonical `claims.text`. On merge, rows are re-pointed from the merged claim to the canonical (see Merge Semantics).

**`claim_merges`** — audit log (makes every merge inspectable and reversible)

```sql
CREATE TABLE claim_merges (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    from_claim_id    UUID NOT NULL REFERENCES claims(id),  -- the tombstoned claim
    into_claim_id    UUID NOT NULL REFERENCES claims(id),  -- the surviving canonical
    similarity_score FLOAT,
    verdict          TEXT,    -- LLM verdict that justified the merge
    model            TEXT,    -- model that produced the verdict
    created_at       TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX claim_merges_into_idx ON claim_merges (into_claim_id);
```

**`jobs`** — as in the 2026-05-23 spec, with the job type changed:

```sql
job_type TEXT NOT NULL CHECK (job_type IN ('resolve'))
```

A `resolve` job runs identity resolution + stance/edge inference in one pass (replaces `conflict_detection`). `api_keys` is unchanged.

### Graphiti / Neo4j

**One node per canonical claim**, created directly (not via the `add_triplet` self-referential `CLAIM`-edge hack from the old plan). `graphiti_node_uuid` is genuinely 1:1 with `claims.id`. Node:

- `name` / `summary` = canonical claim text
- `labels` = `["Claim", <claim_type>]`
- `attributes.claim_id` = FK back to `claims.id`
- `attributes.confidence` = denormalized current score

Inter-claim edges: `SUPPORTS`, `CONTRADICTS` (inferred by the worker), `SUPERSEDES`, `CITES` (explicit, per ADR-007). **`QUALIFIES` is dropped** (it was dead in the old plan and absent from the vision edge set). Equivalence produces **no edge** — it merges.

---

## Identity Resolution

A single LLM **stance check** classifies the relationship between two claims into one of four outcomes:

| Verdict | Meaning | Effect |
|---------|---------|--------|
| `equivalent` | same assertion | **merge** — attach source to the canonical, no new node |
| `supports` | distinct claim that corroborates | new node + `SUPPORTS` edge |
| `contradicts` | distinct claim that opposes | new node + `CONTRADICTS` edge + `[conflicting]` tag |
| `unrelated` | different topic | new node, no edge |

This is `ClaimStanceAgent` — the 2026-05-23 plan's three-way `ConflictCheckerAgent` extended to four outcomes (it returns `unrelated` on any parse failure, unchanged). Embedding similarity is **retrieval only**: it finds candidates above `STANCE_SIMILARITY_THRESHOLD` (config, default `0.75`); the LLM verdict is what decides and what gets logged.

---

## Resolution Flow

### `POST /claims` (fast, non-blocking submission)

```
1. get_or_create source(url, source_type, title)
2. INSERT claims (text, claim_type, confidence=initial_for(type),
                  tags={preliminary} (+[constitutional] if requested),
                  status='pending')  -> new_claim_id
3. INSERT claim_sources (new_claim_id, source_id, submitted_text=text)
4. enqueue resolve job for new_claim_id
5. emit claim.created
6. return 201  (pending canonical claim)
```

Explicit-intent submissions (`supersedes_id` present — i.e. constitutional amendments) **skip equivalence merging** and always become their own canonical node; per ADR-007 `SUPERSEDES` is deliberate and never inferred, so an amendment must not be silently merged into the claim it supersedes. Their `resolve` job goes straight to node creation + the `SUPERSEDES` edge.

### Worker `resolve(claim_id)`

```
load claim (text, claim_type, status); skip if status == 'merged'
is_first_resolution = (status == 'pending')   # a pending claim has exactly ONE claim_sources row
candidates = graphiti node-search(text, label="Claim",
                                  filter status='resolved',
                                  top_k, score >= STANCE_SIMILARITY_THRESHOLD)

verdicts = [(c, ClaimStanceAgent.run(claim.text, c.text)) for c in candidates]

# 1. Equivalence wins first — but ONLY for a pending claim's first resolution.
#    A resolved canonical already has a graph node + edges; merging it away would
#    require deleting that node (violates no-delete). So challenge-driven re-resolution
#    of a resolved claim re-runs edge inference below but never merges the canonical away.
equiv = (highest-similarity candidate whose verdict == 'equivalent') if is_first_resolution else None
if equiv:
    # The pending claim has exactly one claim_sources row -> exactly one source_id.
    re-point that claim_sources row: claim_id -> equiv.claim_id
        (ON CONFLICT (claim_id, source_id) DO NOTHING — source already backs canonical)
    INSERT claim_merges (from=claim_id, into=equiv.claim_id, score, verdict, model)
    UPDATE claims SET status='merged' WHERE id = claim_id   # tombstone, not delete
        # ^ the re-point, claim_merges INSERT, and status UPDATE run in ONE transaction:
        #   a crash between them could leave a pending claim whose only source row
        #   already points elsewhere, which a re-run of resolve would mishandle.
    # M1: confidence is NOT recomputed here — update_claim_confidence() raises
    # NotImplementedError (see Confidence). Reweighting hooks in at beta. No-op for M1.
    emit claim.merged {from: claim_id, into: equiv.claim_id, source_id, score, verdict}
    return                                # no node created for the merged claim

# 2. Otherwise this claim is canonical (first resolution with no equivalent,
#    or a re-resolution of an already-resolved claim — create node only if absent).
if not graphiti_node_uuid:
    node_uuid = graphiti.add_claim_node(text, claim_type, claim_id, confidence)
    UPDATE claims SET graphiti_node_uuid=node_uuid, status='resolved' WHERE id=claim_id
    emit claim.resolved
for (c, verdict) in verdicts:
    if verdict == 'supports':    add_stance_edge(claim, c, 'supports')
    if verdict == 'contradicts': add_stance_edge(claim, c, 'contradicts')
                                 tag both [conflicting]; emit claim.conflict_detected
```

**Relationship to ADR-006/007.** This keeps ADR-006's intent — submission is non-blocking and the claim is *stored regardless* (in PostgreSQL) the moment `POST` returns — but **changes ADR-006's timing**: the graph *node* is created after resolution rather than immediately, so a just-submitted claim is listable in PostgreSQL but absent from semantic search for a few seconds until `resolve` runs. This trade is deliberate (it avoids a transient duplicate node that would later need deleting). ADR-006 should be annotated to record this timing change. Edge inference (`SUPPORTS`/`CONTRADICTS`) remains asynchronous, exactly as ADR-006/007 specify. If Graphiti or the LLM is unavailable, the `resolve` job fails and is retried; the claim stays `pending` until it succeeds.

---

## Merge Semantics

- **Pending-only.** Equivalence merging happens **only on a claim's first resolution** (`status='pending'`). An already-`resolved` canonical owns a graph node and edges; merging it away would require deleting that node, which violates no-delete. A pending claim has exactly one `claim_sources` row, so a merge re-points exactly one source — which is why `claim.merged` carries a single `source_id`.
- A merge **moves provenance, not knowledge**: that one `claim_sources` row re-points to the canonical; the merged `claims` row stays as a `merged` tombstone. No row and no graph node is ever deleted.
- **`merged_into` is derived, not stored.** A claim is merged at most once, so its forward pointer is `claim_merges.into_claim_id` for the row where `from_claim_id = {id}`. The API resolves it on read; there is no column on `claims`. (`merged_from[]` on a canonical is the reverse: `from_claim_id` for all rows where `into_claim_id = {id}`.)
- **Reversible:** to un-merge, read the `claim_merges` row, re-point the affected `claim_sources` row back to `from_claim_id`, set its status to `pending`, and re-enqueue `resolve`. (M1 ships the data to support this; an un-merge endpoint is deferred.)
- **Re-point conflict:** if the canonical already has a `claim_sources` row for the same source, the re-point is a no-op (`ON CONFLICT DO NOTHING`) — that source already backs the claim.
- **Challenge of a merged id:** `POST /claims/{merged_id}/challenge` follows `merged_into` and re-enqueues `resolve` for the canonical.

---

## API

| Method | Path | Behavior |
|--------|------|----------|
| `POST` | `/claims` | Body: `text`, `source_url`, `source_type`, `claim_type`, optional `source_title`, `constitutional` (bool), `supersedes_id`. Creates pending claim + first `claim_sources` row, enqueues `resolve`. Returns 201 with the pending claim. |
| `GET` | `/claims` | Lists canonical claims. Filters: `claim_type`, `tag`, `source_type`, `source_id`, `min_confidence`, `max_confidence`, `status`. **Excludes `merged` by default** (`status IN (pending, resolved)`); opt in via `?status=merged`. Each item includes `source_count`. |
| `GET` | `/claims/{id}` | `resolved`/`pending` → claim with `sources[]` and `merged_from[]`. `merged` → 200 tombstone with `status='merged'` + `merged_into` (frozen text/confidence). Unknown id → 404. |
| `POST` | `/claims/{id}/challenge` | Re-enqueues `resolve` (follows `merged_into` for merged ids). Returns `job_id`. |
| `GET` | `/sources/{id}` | Source record + `claim_count` via the `claim_sources` join. |
| `POST` | `/query` | Hybrid search. Returns canonical claims only (merged claims have no node, so they cannot appear). Each result carries `confidence` and `source_count`. |

No delete endpoint. No `POST /sources`. No sub-resource endpoints — `sources[]` / `merged_from[]` ride inside `GET /claims/{id}`.

### Querying merged claims (summary)

- **`/query`:** structurally invisible — no node was created.
- **`GET /claims`:** hidden by default; reachable via `?status=merged`.
- **`GET /claims/{merged_id}`:** 200 tombstone + `merged_into` pointer (mirrors the `SUPERSEDES` pattern — the old thing stays and points forward).
- **Provenance:** `GET /claims/{canonical_id}` exposes `source_count`, `sources[]`, and `merged_from[]` for the full audit trail in both directions.

---

## Events

| Event | Fired when |
|-------|-----------|
| `claim.created` | `POST /claims` accepted (pending claim exists) |
| `claim.resolved` | Worker created a canonical node (not-equivalent branch) |
| `claim.merged` | A claim folded into a canonical — `{from, into, source_id, score, verdict}` |
| `claim.challenged` | `POST /claims/{id}/challenge` succeeds |
| `claim.conflict_detected` | A `CONTRADICTS` edge is written |
| `claim.tag_changed` | Any tag added/removed (incl. `[conflicting]`, `[constitutional]`) |
| `claim.superseded` | A `SUPERSEDES` edge is written (constitutional amendments) |

Same webhook delivery pattern as the existing `backend/events.py`. `claim.challenged` carries the **canonical** claim id actually re-enqueued (after following `merged_into` for a merged id), plus the originally-requested id. `claim.resolved` and `claim.merged` are new events not in the M1 milestone's event list (which predates this spec) — the milestone event list is amended to include them.

---

## Confidence Scoring

Stubbed for M1, consistent with the 2026-05-23 decision: `get_initial_confidence_for_claim(claim_type)` returns per-type defaults (`empirical 0.3`, `methodological 0.4`, `conceptual 0.5`, `boundary 0.4`); `update_claim_confidence(...)` raises `NotImplementedError`.

This design adds the **plumbing** for source-weighted confidence without implementing the formula: `claim_sources` makes the independent-source count queryable per claim, and the merge path is where reweighting will hook in. Documented for beta:

- More independent sources backing a claim → higher confidence (corroboration).
- Same source contributing again → reduced weight (no self-corroboration).
- Tag thresholds: `[verified] ≥ 0.85`, `[preliminary]` 0.31–0.84, `[disputed] ≤ 0.30`.

---

## Constitutional Claims

M1 **delivers:** an optional `constitutional: true` on `POST /claims` adds the `[constitutional]` tag; `supersedes_id` writes a `SUPERSEDES` edge on amendment and emits `claim.superseded`; explicit-intent claims bypass equivalence merging (above).

M1 **defers:** admin-only write. Auth is M3, so submission carries a `# TODO: auth — admin only` stub and is not enforced. The M1 milestone Definition of Done line *"Constitutional claims … can only be written by admin"* is reworded to *"Constitutional claims are tagged `[constitutional]` and carry a `SUPERSEDES` edge on amendment; admin-only write enforced in M3."*

---

## Idempotent Initialization

`init_postgres()` becomes pure `CREATE TABLE IF NOT EXISTS` for `sources`, `claims`, `claim_sources`, `claim_merges`, `jobs`, `api_keys`. **No `DROP` on startup** — the every-restart wipe in the old plan would erase M2's seeded claims.

The one-time papers→claims hard cut moves to an explicit, deliberately-run reset: a `pixi run db-reset` task that drops, in FK-safe order, the legacy and prior tables — `jobs`, `claim_merges`, `claim_sources`, `claims`, `paper_revisions`, `papers` (each `IF EXISTS … CASCADE`) — then re-runs `init_postgres()`. `sources` and `api_keys` are preserved. Run once during the M1 migration, never on boot.

---

## How the Five Review Fixes Land

| # | Original issue | Resolution |
|---|----------------|------------|
| 1 | `CONFLICT_SIMILARITY_THRESHOLD` declared, never used | Now `STANCE_SIMILARITY_THRESHOLD`, used to gate retrieval candidates for both equivalence and stance. Load-bearing config. |
| 2 | `graphiti.search()` returns edges; self-`CLAIM`-edge hack feeds stance edges back as candidates | Killed at the root: one node per canonical claim created directly; node-search over `Claim` label; `graphiti_node_uuid` genuinely 1:1. |
| 3 | Flagship detect/merge path had no test | Integration test drives `resolve` with mocked retrieval + verdicts, asserting both branches (equivalent → re-point + `claim_merges` + tombstone; not-equivalent → node + `CONTRADICTS` + `[conflicting]`). |
| 4 | Constitutional under-delivered vs DoD | `[constitutional]` tag + `SUPERSEDES` delivered; admin-only explicitly deferred to M3 with DoD reworded. |
| 5 | `DROP TABLE` on every boot | Idempotent `CREATE IF NOT EXISTS`; hard cut moved to `pixi run db-reset`. |

---

## What's Superseded in the 2026-05-23 Spec

- The `claims` DDL (single `source_id` FK) → replaced by canonical `claims` + `claim_sources`.
- `add_claim_node` self-referential `CLAIM`-edge / `add_triplet` dedup model → direct node creation.
- `ConflictCheckerAgent` (3-way) → `ClaimStanceAgent` (4-way, adds `equivalent`).
- `conflict_detection` job/runner → `resolve` job/runner.
- The missing `graphiti_node_uuid` column (drift between that spec's DDL and its plan) is now explicit.
- The dead `QUALIFIES` edge is dropped.

The rest of the 2026-05-23 spec (sources table, removed paper endpoints/agents/extraction, auth-deferred, event delivery pattern) stands.

---

## What's Deferred

| Item | When |
|------|------|
| Source-weighted confidence formula | Beta |
| Un-merge API endpoint (data + reversibility ship in M1) | Post-M1 |
| Un-merge corner case: if the original merge hit `ON CONFLICT DO NOTHING` (source already backed the canonical), there is no `claim_sources` row to move back, so the original cannot be fully reconstructed | Note for beta un-merge work |
| Transitive merge (new claim equivalent to two existing canonicals) — M1 merges into the highest-similarity one and flags nothing | Post-M1 |
| Admin-only write on constitutional claims | M3 (auth) |
| Source nodes in Graphiti | M2 |
| Court / formal dispute resolution | Post-MVP |

---

## Open Questions / Risks

- **LLM false-merge** remains possible; mitigated by the `claim_merges` audit log and reversibility, not eliminated. Acceptable given merges are inspectable and undoable.
- **Two pre-existing canonicals both equivalent** to a new claim indicates they should have been merged earlier; M1 merges into the best match and does not attempt transitive consolidation (deferred).
- **Concurrent-submission race:** two equivalent claims submitted close together can both be `pending` when their `resolve` jobs run. Each search filters candidates to `status='resolved'`, so neither sees the other and **both become canonical** — a duplicate that no later pass reconciles in M1 (it would need the deferred transitive consolidation, or a challenge on one of them). Accepted for M1; the merge log + reversibility make it correctable later.
- **Async window:** a just-submitted claim is in PostgreSQL (listable) but not in semantic search until `resolve` completes. Acceptable for M1.
