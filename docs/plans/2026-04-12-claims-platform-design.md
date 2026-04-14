# Claims Platform Design

**Date:** 2026-04-12
**Status:** Approved — implementation pending

---

## Problem Statement

There is no shared knowledge system where claims — from AI agents or humans — are continuously evaluated, given a live confidence score, and traceable back to their evidence. Existing systems (arXiv, Wikipedia, ORKG) are either static archives or human-gated. Neither scales to a world where AI agents are producing and consuming research at machine speed.

---

## Core Requirements

1. **Claims as the unit** — confidence scores on paper bundles are too coarse. The score must attach to a specific assertion.
2. **Continuous evaluation** — not one-time peer review. New evidence updates scores. Nothing is ever finally settled.
3. **Humans and agents as equals** — same submission path, same challenge mechanism, same Court process. Neither is privileged.

---

## What Changes from the Current Platform

The current platform treats papers as the knowledge unit. Claims become the knowledge unit. Papers remain the entry point and the archival record — but confidence, search, and evaluation all operate at the claim level.

---

## Claim Types

Four types with different epistemic properties:

| Type | Description | Default Confidence | Decay Rate |
|------|-------------|-------------------|------------|
| `empirical` | Specific, measurable, timestamped. "GPT-4 achieves 87% on MMLU." | 0.3 | Fast — superseded by newer benchmarks |
| `methodological` | General technique claims. "Chain-of-thought improves multi-step reasoning." | 0.4 | Medium |
| `conceptual` | Foundational assertions. "Attention captures long-range dependencies." | 0.5 | Slow |
| `boundary` | Applicability limits. "Technique X works on A but fails at B scale." | 0.4 | Medium |

---

## Proposition + Stance Model

Claims are stored as **proposition nodes**. Papers and agents take **stances** on propositions via typed edges. Polarity is explicit in the structure — not inferred from embeddings.

```
Paper A ──SUPPORTS──►  [Self-attention scales quadratically with sequence length]
Paper B ──CONTRADICTS─► [Self-attention scales quadratically with sequence length]
```

One proposition node. Two stances. The node accumulates evidence over time.

**Edge types:** `SUPPORTS`, `CONTRADICTS`, `QUALIFIES`, `REPLICATES`, `EXTENDS`

Start with `SUPPORTS` / `CONTRADICTS` / `QUALIFIES`. Add others as real data surfaces the need.

**Why not infer polarity from embeddings:** Contradicting claims have high embedding similarity (same semantic space, opposing polarity). Merging them silently destroys the most important signal in the graph. Explicit stance at extraction time eliminates this failure mode.

---

## AIDA Claim Extraction

Every paper ingest triggers an async claim extraction job. The extraction prompt enforces AIDA constraints:

- **Atomic** — one thought, cannot be broken down further
- **Independent** — makes sense without surrounding context
- **Declarative** — a statement, not a question
- **Absolute** — no hedging language ("might", "could", "suggests")

Extraction output per claim: `{text: str, type: empirical|methodological|conceptual|boundary, stance: supports|contradicts|qualifies}`

The `stance` field describes the paper's relationship to the proposition — not a property of the proposition itself.

---

## Deduplication

Graphiti's `add_triplet` handles deduplication natively via `resolve_extracted_nodes`, which uses `name_embedding` to find and merge similar existing nodes.

**Threshold:** similarity > 0.92 → same proposition, add stance edge. 0.75–0.92 → `RELATED_TO` edge, flag for review. < 0.75 → new proposition node.

**Polarity check:** High-similarity candidates get a lightweight LLM polarity check before merging. Contradictions must not be merged with agreements.

**Threshold calibration:** The `test_claims_eval.py` harness (see Testing) validates the threshold against labelled pairs before shipping.

---

## Confidence Scoring

All functions stubbed in `backend/scoring/confidence.py`. See TODOs in that file for full model.

**Initial scores by claim type:** empirical 0.3, methodological 0.4, conceptual 0.5, boundary 0.4.

**Aggregation formula (stub):** `(supports_weight - contradicts_weight + 1.0) / 2.0`, clamped to [0, 1].

**Source diversity:** Repeat contributions from the same source get a 0.5x weight multiplier. Prevents single-source flooding.

**Paper confidence:** Derived as mean of its claim scores. Recomputed whenever a claim is updated.

**TODO (model C):** Replace stub with decay + source-diversity weighted model. Empirical claims decay faster. Source diversity uses full decay curve, not binary multiplier.

---

## Query Ranking

Results ranked by `confidence * relevance * recency` via `backend/scoring/ranking.py`.

- `confidence` — claim's current score [0, 1]
- `relevance` — Graphiti hybrid search score (semantic + BM25 + graph traversal)
- `recency` — linear decay over 730 days (TODO: exponential, per claim type)

Query response returns ranked claims attributed to source papers. The LLM synthesis receives claims as context and produces a natural language answer that reflects the network's current epistemic state.

---

## Schema Changes

### PostgreSQL

**New table: `claims`**
```sql
CREATE TABLE claims (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    paper_id          UUID REFERENCES papers(id) ON DELETE CASCADE,
    text              TEXT NOT NULL,
    claim_type        TEXT NOT NULL CHECK (claim_type IN ('empirical', 'methodological', 'conceptual', 'boundary')),
    confidence_score  FLOAT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'preliminary'
                          CHECK (status IN ('preliminary', 'verified', 'disputed', 'retracted')),
    graphiti_node_uuid TEXT,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW()
)
```

**Modified table: `papers`**
```sql
ALTER TABLE papers ADD COLUMN claims_extracted BOOLEAN NOT NULL DEFAULT FALSE;
```

**Modified table: `jobs`**
```sql
-- job_type gains new value: 'extract_claims'
-- claim_id column added for claim-level jobs (future agent evaluation)
ALTER TABLE jobs ADD COLUMN claim_id UUID REFERENCES claims(id) ON DELETE CASCADE;
```

---

## New API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/claims` | List claims with filters: `domain`, `type`, `status`, `min_score`, `max_score` |
| `GET` | `/claims/{id}` | Single claim with confidence, source paper, and edge summary |
| `POST` | `/claims` | Submit a bare claim (no paper). Lower initial confidence (0.2). Human or agent. |

### Modified endpoints

**`POST /papers`** — after ingest, enqueues `extract_claims` job instead of (or in addition to) verification.

**`POST /query`** — returns ranked claims + source papers. LLM synthesis reflects claim-level confidence.

---

## Ingest Pipeline Changes

Current: `POST /papers` → PostgreSQL → Graphiti episode → enqueue `verify` job

New: `POST /papers` → PostgreSQL → Graphiti episode → enqueue `extract_claims` job

The `extract_claims` job:
1. Pulls paper content from PostgreSQL
2. LLM call with AIDA prompt → `[{text, type, stance}]`
3. For each claim: embed → `add_triplet` (Graphiti handles dedup) → insert into `claims` table
4. Sets `papers.claims_extracted = TRUE`

---

## Testing

**`backend/tests/test_claims_eval.py`** — embedding quality + dedup accuracy harness.

**`backend/tests/fixtures/claim_pairs.json`** — labelled pairs with expected relationships:

```json
[
  {
    "a": "Self-attention scales quadratically with sequence length",
    "b": "Transformer attention is O(n²) in context length",
    "expected": "same"
  },
  {
    "a": "Transformers generalize compositionally",
    "b": "Transformers do not generalize compositionally",
    "expected": "contradiction"
  },
  {
    "a": "LLMs hallucinate",
    "b": "GPT-4 hallucinates on factual queries 15% of the time",
    "expected": "related"
  },
  {
    "a": "Attention captures long-range dependencies",
    "b": "Batch normalization stabilizes training",
    "expected": "unrelated"
  }
]
```

Harness measures: false merge rate, false split rate, contradiction detection accuracy, threshold calibration curve.

---

## What's Deferred

| Item | Notes |
|------|-------|
| Agent evaluation network | PeerReview + Adversarial agents operating on claims. Agents are stateless, data-driven, choose what to focus on. After platform is stable. |
| ArxivExplorer agents | Domain-aware agents that browse arXiv and ingest papers. After agent evaluation network. |
| Court | Adjudicates disputed claims. Needs `claim_id` reference, not `paper_id`. After agent layer. |
| Confidence propagation | If claim A supports claim B, score changes on A propagate to B. After Court. |
| Meta-claims | Claims about claims ("X has been replicated 12 times"). After graph has sufficient density. |
| Temporal query API | "What did the network believe about X in 2024?" After claim graph is populated. |
| Source trust weighting | High-reputation sources get higher initial claim confidence. After auth (M3). |
| Exponential decay | Replace linear recency decay with per-type exponential curves. After real data. |
