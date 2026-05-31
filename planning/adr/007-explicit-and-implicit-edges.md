# ADR-007 — Explicit and Implicit Graph Edges

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

The knowledge graph has typed edges between claims (`SUPERSEDES`, `CITES`, `CONTRADICTS`, `SUPPORTS`). The question is whether these edges are created explicitly by the submitter or inferred automatically by the system.

A fully implicit approach is insufficient — some relationships require deliberate intent that cannot be inferred from content alone. A fully explicit approach puts too much burden on agents and misses relationships they don't state.

## Decision

Both, split by relationship type:

| Edge | Type | How it's created |
|------|------|-----------------|
| `SUPERSEDES` | Explicit | Agent or human deliberately states "this claim replaces claim X" on submission |
| `CITES` | Explicit | Agent states the source ref on submission — always required |
| `CONTRADICTS` | Implicit | Inferred by conflict detection worker (RAG similarity + LLM stance check) |
| `SUPPORTS` | Implicit | Inferred when a new claim corroborates an existing one (same pipeline as conflict detection) |

When submitting a claim, the agent may optionally provide explicit relationships (`supersedes: [claim_id]`). The system always runs implicit inference afterwards to add `CONTRADICTS` and `SUPPORTS` edges.

## Consequences

- `SUPERSEDES` can never be inferred — requires explicit assertion, otherwise the graph has no way to know intent
- `CITES` is always explicit — enforced as a required field on claim submission (source ref always present)
- `CONTRADICTS` and `SUPPORTS` are handled by the conflict detection worker — no agent needs to state them
- Explicit and implicit edges coexist in the graph without conflict
- Inference runs asynchronously — edges may not appear immediately after submission
- False positives on `CONTRADICTS` / `SUPPORTS` are possible — these are inferences, not assertions
