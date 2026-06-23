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

`backend/scoring/confidence.py` splits into a pure core and an async wrapper:

```python
def score_from_evidence(
    prior: float,                  # p_type in [0,1], from get_initial_confidence_for_claim
    direct_sources: list[Source],  # distinct sources backing this claim (post-merge), with repeats
    supporting: int,               # count of claims SUPPORTING this one
    contradicting: int,            # count of claims CONTRADICTING this one
    reviews: list[ReviewVerdict],  # reviewer verdicts (M4 slot; empty until then)
) -> float:
    """Pure, synchronous, no I/O. Returns confidence in [0,1]. Unit-testable in isolation."""

async def recompute_claim_confidence(claim_id: str, conn) -> float:
    """Gather evidence from Postgres (claim_sources) + Graphiti (edges), call
    score_from_evidence, write confidence + recomputed tags to the claim row, return
    the new score. Pure-derived: idempotent, safe to call any number of times."""
```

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
| Same source repeated | α | `0.5 × w_authority` (self-corroboration discount) |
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
| `CONF_W_SUPPORT` | 0.5 | One supporting claim |
| `CONF_W_CONTRADICT` | 0.5 | One contradicting claim |
| `CONF_W_REVIEW` | 3.0 | One reviewer verdict |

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

- **Score band** (exactly one): `verified` ≥ `CONF_TAG_VERIFIED` (0.85) ·
  `preliminary` in between · `disputed` ≤ `CONF_TAG_DISPUTED` (0.30).
- **`conflicting`**: present iff the claim has ≥1 CONTRADICTS edge — independent of score
  (a claim can be both `verified` and `conflicting`).
- **Preserved**: `constitutional`, `legacy`, and any other externally-set tags are never
  added or removed here.

## When recompute fires

Confidence is derived, so it recomputes exactly when a claim's evidence set changes:

- **Resolve time** — after edges/merges for the incoming claim are written, recompute the
  incoming claim **and** every existing claim it newly SUPPORTS/CONTRADICTS (their evidence
  changed too).
- **Reviewer verdict** (M4) — recompute the reviewed claim.
- **Merge / merge-reversal** — recompute the canonical claim (its source set changed).

All recomputes run inside the existing resolve transaction so confidence + tags + edges
commit atomically.

## Error handling

- If the graph/embedder is unreachable while gathering edges, raise `ResolveInfraError`
  (the established pattern) → the job is marked `failed`; a stale or half-computed score is
  never silently committed.
- `α + β > 0` always holds (κ > 0); the pure core asserts it.
- Idempotent by construction: re-running on unchanged evidence yields an identical score.

## Testing

- **Pure core (`score_from_evidence`)** — table-driven unit tests: the worked example,
  threshold boundaries, empty-evidence = prior.
- **Properties** — corroboration is monotonic ↑ and bounded < 1; contradictions ↓;
  diminishing returns (Δ from the 5th source < Δ from the 2nd); score ∈ [0, 1] always.
- **Tag derivation** — boundaries (0.30/0.31, 0.84/0.85); `conflicting` independent of band.
- **Integration** — submit claim → add an independent supporting claim → assert the score
  rises and `preliminary` → `verified` transition; add a contradicting claim → assert the
  `conflicting` tag appears and the score drops.

## Dependencies & follow-ups

- M1 complete (claims, edges, `claim_sources`, resolve transaction) — satisfied.
- The **reviewer-verdict slot** is designed here but only wired once M4 produces reviewer
  verdicts; until then `reviews` is always empty and the model is fully functional without
  it.
- Post-MVP: surface evidence count / certainty band; agent-reputation-weighted authority;
  calibrate κ and weights against real seeded data.
</content>
</invoke>
