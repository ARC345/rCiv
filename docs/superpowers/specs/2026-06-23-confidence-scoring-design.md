# Confidence Scoring Design Spec

**Date:** 2026-06-23
**Milestone:** unblocks the MVP bar in `planning/VISION.md` ("ranked, **confidence-scored** claims") — promotes the M1 stub (`backend/scoring/confidence.py`) to a real model.

## Overview

A claim's confidence is a single scalar in `[0, 1]` that answers "how believed is this
claim, given the evidence currently in the graph." It is **derived from graph state** —
recomputed from the claim's current sources and edges whenever that evidence changes —
not accumulated by mutating a stored value per verdict. Derivation makes the score
idempotent, auditable ("here is exactly the evidence that produced 0.69"), drift-free,
and safe across merge reversal.

The combination model is **Bayesian Beta evidence accumulation**: the claim type seeds a
Beta prior; each piece of evidence adds weighted pseudo-counts toward "supported" (α) or
"against" (β); confidence is the posterior mean `α / (α + β)`. This gives natural
bounding in `[0, 1]`, built-in diminishing returns (the 6th corroboration moves the score
less than the 2nd), and a legible audit story.

This replaces the unimplemented `update_claim_confidence(claim_id, stance, weight,
source_id)` stub (which raised `NotImplementedError`). Nothing in M1 calls that stub, so
there is no migration burden.

## Non-goals

- **Recency is not part of confidence.** Confidence is *how-believed*, not *how-fresh*;
  recency stays in `backend/scoring/ranking.py` (query-time ranking).
- **Certainty is not separately surfaced.** The posterior mean alone does not distinguish
  a 1-vs-1 evidence split from a 50-vs-50 split (both ≈ 0.5). Acceptable for a single
  scalar at MVP; exposing an evidence-count / certainty band is a future addition.
- **Agent reputation weighting is out.** Source authority is a fixed table by
  `source_type`; per-agent acceptance-rate weighting is a post-MVP open question
  (`planning/CIVILIZATION.md`).

## Interface & module shape

This design spans three units with clear boundaries:

**1. Pure scoring core** — `backend/scoring/confidence.py`, no I/O:

```python
def score_from_evidence(
    prior: float,                  # p_type in [0,1], from get_initial_confidence_for_claim
    direct_sources: list[SourceRef],   # sources backing this claim (post-merge), repeats included
    supporting: int,               # count of claims SUPPORTING this one
    contradicting: int,            # count of claims CONTRADICTING this one
    reviews: list[ReviewVerdict],  # reviewer verdicts (M4 slot; empty until then)
) -> float:
    """Pure, synchronous, no I/O. Returns confidence in [0,1]. Unit-testable in isolation."""
```

The two input types are **new lightweight value objects defined in this module** (not
existing DB/Pydantic models — the pure core must stay I/O-free and trivially constructible
in tests):

- `SourceRef = (source_id: str, source_type: str)`. `source_type` drives the
  `w_authority` lookup; **`source_id` is the dedup key** for the self-corroboration
  discount (two rows with the same `source_id` are "the same source"; same `source_type`
  but different `source_id` are independent). The orchestrator builds this list from
  `claim_sources` joined to `sources`.
- `ReviewVerdict = (polarity: Literal["positive", "negative"])`. Positive adds
  `w_review` to α, negative to β. Empty list until M4 — the only field the core needs.

**2. Edge-count primitive (new graph unit)** — `backend/db/claims_graph.py`. The graph
store (Neo4j via Graphiti) is the only place inbound stance edges live, and no function to
*count* them exists today (only `add_claim_node` / `add_stance_edge`). This unit adds one:

```python
async def count_stance_edges(graphiti, node_uuid: str) -> tuple[int, int]:
    """Return (supporting, contradicting) confidence-evidence counts for a claim node.
    Support is DIRECTIONAL (inbound SUPPORTS only); contradiction is SYMMETRIC (CONTRADICTS
    in both directions). SUPERSEDES / CITES excluded. The sole new graph read."""
```

**Support is directional; contradiction is symmetric.** `add_stance_edge` writes edges
*source → target* with the **new** claim as source and the **candidate** as target.

- **SUPPORTS — inbound only.** "Claims that support X" are edges whose *target* is X:
  `MATCH (c)-[s:RELATES_TO]->(x {uuid}) WHERE s.name='SUPPORTS'`. Corroboration is
  directional — a claim is *not* corroborated by the claims it itself supports, so a fresh
  claim with only outbound SUPPORTS is scored from prior + its own sources until later
  claims point at it.
- **CONTRADICTS — both directions.** A claim is *party to a conflict* regardless of which
  side raised it. Counting inbound-only would be wrong: in `run_resolve` the **incoming**
  claim is the *source* of its contradicts edge (outbound), so an inbound-only count would
  return 0 for it and `derive_tags` would strip the `conflicting` tag that
  `_tag_conflicting` sets on both claims — a silent inconsistency. So CONTRADICTS is counted
  symmetrically (`MATCH (x {uuid})-[k:RELATES_TO]-(:Entity) WHERE k.name='CONTRADICTS'`,
  each edge counted once). This keeps recompute consistent with `_tag_conflicting` and with
  M1's "tag the conflicting pair" semantics, and means a contradiction lowers the
  confidence of *both* claims (both are now contested).
- **SUPERSEDES and CITES are excluded** — not confidence evidence.

**3. Async orchestrator** — `backend/scoring/confidence.py`:

```python
async def recompute_claim_confidence(claim_id: str, pool, graphiti) -> float:
    """Gather evidence — claim_sources from Postgres (its own pool.connection()) and
    stance-edge counts from Graphiti via count_stance_edges — call score_from_evidence,
    then write confidence + recomputed tags to the claim row in one UPDATE. Returns the
    new score. Pure-derived: idempotent, safe to call any number of times."""
```

The orchestrator takes **both** `pool` and `graphiti` because evidence lives in two stores;
a lone Postgres connection cannot reach the edges. It opens its own short-lived
`pool.connection()`, matching the existing `_merge` / `_tag_conflicting` helpers in
`resolve.py`. In that same read it pulls the claim's `graphiti_node_uuid` (already a column
on the `claims` row) to pass to `count_stance_edges` — no separate graph lookup to resolve
`claim_id` → node uuid.

- `get_initial_confidence_for_claim(claim_type)` is unchanged; it now supplies the
  **prior** input rather than the final stored value.
- The old `update_claim_confidence` is **deleted**.

## The formula

```
α₀ = p_type · κ            β₀ = (1 − p_type) · κ          # κ = prior strength
α  = α₀ + Σ direct_source_w + supporting · w_support + Σ reviewer_pos_w
β  = β₀ +                     contradicting · w_contradict + Σ reviewer_neg_w
confidence = α / (α + β)
```

### Evidence weights

| Evidence | Goes to | Weight |
|---|---|---|
| Distinct source backing the claim (`claim_sources`, post-merge) | α | `w_authority(source_type)` |
| Same source repeated | α | `0.5 × w_authority` (self-corroboration discount) — **first occurrence full weight, every subsequent occurrence 0.5×** |
| A claim that SUPPORTS this one | α | flat `w_support` |
| A claim that CONTRADICTS this one | β | flat `w_contradict` |
| Reviewer verdict, positive (M4) | α | `w_review` |
| Reviewer verdict, negative (M4) | β | `w_review` |

### Default parameters (all in `backend/constants.py`, tunable without touching logic)

| Constant | Default | Meaning |
|---|---|---|
| `CONF_PRIOR_STRENGTH` (κ) | 4.0 | Weight of the type prior vs. evidence |
| `w_authority`: arxiv / doi | 1.0 | Peer-review-adjacent sources |
| `w_authority`: url | 0.6 | General web |
| `w_authority`: agent | 0.4 | Civilization-produced claims |
| `w_authority`: *unknown/future type* | 0.4 | Fallback to the lowest tier (mirrors the 0.4 default in `get_initial_confidence_for_claim`) |
| `CONF_W_SUPPORT` | 0.5 | One supporting claim |
| `CONF_W_CONTRADICT` | 0.5 | One contradicting claim |
| `CONF_W_REVIEW` | 3.0 | One reviewer verdict |

Thresholds reuse the **existing** `constants.py` values — `VERIFIED_THRESHOLD` (0.85) and
`DISPUTED_THRESHOLD` (0.30) — rather than introducing parallel names. The new κ/weight
constants are added alongside them.

### Key modeling choices

- **Support/contradict edges contribute a *flat* weight, not the neighbor's own
  confidence.** This avoids recursive recompute cascades and order/depth-sensitivity. The
  neighbor's own credibility is already captured by *its* sources; folding its confidence
  in here would double-count it.
- **An evidence-free claim sits exactly at its type prior** (`α₀/(α₀+β₀) = p_type`),
  matching the current submit-time behavior.

### Worked example

Empirical claim, `p_type = 0.3`, κ = 4 → α₀ = 1.2, β₀ = 2.8:

| Event | α | β | confidence |
|---|---|---|---|
| Submitted, 1 arxiv source | 2.2 | 2.8 | **0.44** |
| +2 more independent arxiv sources | 4.2 | 2.8 | **0.60** |
| +1 contradicting claim | 4.2 | 3.3 | **0.56** |
| +reviewer confirms | 7.2 | 3.3 | **0.69** |

## Tag derivation

Tags recompute in the same write as confidence. `recompute_claim_confidence` owns exactly
two things and leaves all other tags untouched:

- **Score band** (exactly one): `verified` ≥ `VERIFIED_THRESHOLD` (0.85) ·
  `preliminary` in between · `disputed` ≤ `DISPUTED_THRESHOLD` (0.30).
- **`conflicting`**: present iff the claim has ≥1 CONTRADICTS edge — independent of score
  (a claim can be both `verified` and `conflicting`).
- **Preserved**: `constitutional`, `legacy`, and any other externally-set tags are never
  added or removed here.

## When recompute fires

Confidence is derived, so it recomputes exactly when a claim's evidence set changes:

- **Resolve time** — after edges/merges for the incoming claim are written, recompute the
  incoming claim **and** every existing claim it newly SUPPORTS/CONTRADICTS (their evidence
  changed too). That second set is small and already bounded: it is the threshold-gated
  (`STANCE_SIMILARITY_THRESHOLD`) candidate set from the hybrid search, not the whole graph
  — so the fan-out is a handful of recomputes, no batching machinery needed. The peers are
  known at the call-site by their `cand_claim_id` (carried alongside `cand_uuid` in each
  verdict), so the call passes the **peer's `claim_id`** to `recompute_claim_confidence`.
- **Reviewer verdict** (M4) — recompute the reviewed claim.
- **Merge / merge-reversal** — recompute the canonical claim (its source set changed).

**No cross-store transaction is claimed.** `resolve.py` today is a sequence of independent
`pool.connection()` blocks plus Graphiti writes to a separate store (Neo4j); there is no
enclosing transaction, and this design does **not** introduce one. Each recompute is a
**follow-on write** appended after the evidence (edges/merges) it reads has been committed,
reusing the same per-operation connection pattern as `_merge` / `_tag_conflicting`. The
correctness guarantee is therefore narrower than atomicity and stated precisely in the next
section.

## Error handling

- **The guarantee (not atomicity):** evidence is gathered *first* (Postgres read +
  `count_stance_edges`); only if both reads succeed does the orchestrator issue a single
  `UPDATE` writing confidence **and** tags together. So a claim row is never left with a
  score updated but tags stale, or vice-versa — the row moves as one. If the graph read
  fails, the orchestrator raises `ResolveInfraError` (the established pattern) *before* any
  write → the job is marked `failed` and the row keeps its prior committed score. What is
  *not* guaranteed is atomicity between the edge writes and the recompute; because recompute
  is derived and idempotent, a crash between them is self-healing — the next recompute of
  that claim reads the now-committed edges and converges to the correct score.
- `α + β > 0` always holds (κ > 0); the pure core asserts it.
- Idempotent by construction: re-running on unchanged evidence yields an identical score.
  This is what makes the non-atomic, follow-on-write approach safe.

## Testing

- **Pure core (`score_from_evidence`)** — table-driven unit tests: the worked example,
  threshold boundaries, empty-evidence = prior.
- **Properties** — corroboration is monotonic ↑ and bounded < 1; contradictions ↓;
  diminishing returns (Δ from the 5th source < Δ from the 2nd); score ∈ [0, 1] always.
- **Tag derivation** — boundaries (0.30/0.31, 0.84/0.85); `conflicting` independent of band.
- **`count_stance_edges`** — a small graph test: create two nodes + a SUPPORTS edge,
  assert `(1, 0)`; add a SUPERSEDES edge, assert it is **not** counted.
- **Integration** — submit claim → add an independent supporting claim → assert the score
  rises and `preliminary` → `verified` transition; add a contradicting claim → assert the
  `conflicting` tag appears and the score drops.
- **Existing test to update:** `backend/tests/test_scoring.py` currently imports
  `update_claim_confidence` and asserts it raises `NotImplementedError`
  (`test_update_raises_not_implemented`). Deleting the function makes that a collection-time
  `ImportError` that would break the whole module (including the passing
  `test_initial_confidence`). The import line and that test must be removed and replaced
  with the new `score_from_evidence` table-driven tests.

## Dependencies & follow-ups

- M1 complete (claims table, `claim_sources`, stance edges written by `add_stance_edge`,
  the resolve flow) — satisfied. Note M1 has **no** enclosing resolve transaction; this
  design works with that reality (see "Error handling") rather than assuming one.
- **New code this design introduces:** the pure `score_from_evidence` core, the
  `count_stance_edges` graph primitive (no edge-count query exists in `claims_graph.py`
  today), the `recompute_claim_confidence` orchestrator, the new `constants.py` entries,
  and recompute call-sites in `resolve.py`.
- The **reviewer-verdict slot** is designed here but only wired once M4 produces reviewer
  verdicts; until then `reviews` is always empty and the model is fully functional without
  it.
- Post-MVP: surface evidence count / certainty band; agent-reputation-weighted authority;
  calibrate κ and weights against real seeded data.
</content>
</invoke>
