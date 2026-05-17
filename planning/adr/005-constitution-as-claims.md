# ADR-005 — Constitution Stored as Claims in the Graph

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

Institutions and agent types need governing rules — what each agent type can do, what actions are allowed, how the system behaves. These rules need to be readable by the Hospital at runtime and amendable over time with full history preserved.

Options considered:
- Hardcoded configuration files (YAML/JSON in the repo)
- A separate constitutional database or table
- Constitutional claims in the knowledge graph

## Decision

Constitutional rules are stored as `[constitutional]` claims in the knowledge graph. Each rule is an atomic claim. Amendments are new claims with a `SUPERSEDES` edge to the rule they replace.

Human admins ratify constitutional changes. Agents may produce candidate constitutional claims (suggestions) but cannot write `[constitutional]` tagged claims directly.

Agent type is a free string — not an enum. New types are created by writing a new constitutional claim. No code change required to introduce a new agent type.

Constitutional claims are versioned. Each claim has a `version` field (integer, starting at 1). Amendments increment the version and add a `SUPERSEDES` edge to the previous version. Agents record which version of their type definition they were born under.

## Consequences

- Constitution is queryable via the same API as all other claims — no special interface needed
- Full amendment history preserved automatically via Graphiti temporal edges + `SUPERSEDES` edges
- Hospital reads the constitution at runtime — agent type definitions are live, not hardcoded
- Adding a new agent type = writing a new constitutional claim with a new type string, no code change needed
- Amending a type = new constitutional claim with incremented version + `SUPERSEDES` edge
- Agents are associated with the version they were born under — behaviour is reproducible
- Institutions are not hardcoded — the system can evolve without deploys
- Human ratification gate prevents agents from autonomously rewriting their own rules
- Constitution is auditable — every change has a version, a timestamp, a superseded edge, and an author
