# ADR-006 — Conflict Detection via RAG + LLM Stance Check

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

When a new claim is added, the system needs to detect if it conflicts with existing claims. Conflicts need to be surfaced in query results and eventually routed to Court for formal resolution.

Options considered:
- Court handles all conflict detection and resolution (heavyweight, blocks the pipeline)
- Pure embedding similarity (misses stance — "X causes Y" and "X prevents Y" are similar embeddings)
- RAG similarity search + lightweight LLM stance check

## Decision

Conflict detection runs automatically on every new claim:

1. Graphiti hybrid search finds semantically similar existing claims
2. A lightweight LLM call checks stance — does the new claim contradict any of the candidates?
3. If conflict found, both claims are tagged `[conflicting]`

Court is a separate, deferred system for formal resolution of flagged conflicts. Detection and resolution are decoupled.

## Consequences

- Conflict detection is non-blocking — claim is stored regardless of conflicts found
- `[conflicting]` tags are added asynchronously as a background job
- Court is not needed for MVP — conflicts are detected and surfaced, resolution comes later
- False positives are possible (LLM stance check is imperfect) — `[conflicting]` is a flag, not a verdict
- Embedding similarity alone is insufficient for stance — the LLM check is necessary
- Detection cost is one hybrid search + one small LLM call per new claim — acceptable at scale
