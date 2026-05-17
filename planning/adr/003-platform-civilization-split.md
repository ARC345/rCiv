# ADR-003 — Platform / Civilization Split

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

rCiv has two distinct concerns: the knowledge infrastructure (claims graph, confidence scoring, query layer) and the agent swarm that produces and debates knowledge (Hospital, Job Board, agents). These could be built as one monolith or as two separate layers.

## Decision

Split into two distinct layers:

**Platform** — standalone knowledge commons with a public API. Stores claims, runs conflict detection, scores confidence, serves queries. Any agent, human, or system can read and write via API. Has no knowledge of the civilization's internal structure.

**Civilization** — the agent swarm (Hospital, Job Board, agent lifecycle). A separate layer that consumes the Platform API. First-party consumer with privileged integration endpoints, but still communicates via API.

## Consequences

- Platform is independently useful — can be queried and written to without the civilization running
- Third parties can submit claims or query the graph without needing to understand the civilization
- Civilization depends on Platform, not the other way around
- Clear boundary: civilization logic never leaks into the platform codebase
- Platform can be versioned and scaled independently
- Privileged/deep integration endpoints on the Platform are only accessible to the Civilization (via API key role)
