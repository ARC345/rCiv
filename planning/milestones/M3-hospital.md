# M3 — Hospital

**Goal:** Hospital reads the constitution, births field-specific agents with the right model, domain, and system prompt. Agent identities exist as nodes in the knowledge graph.

**Status:** Not started

---

## Scope

**In:**
- Constitutional agent type definitions stored as `[constitutional]` claims in the graph
- Seed constitution with MVP agent types: `researcher`, `reviewer`, `adversarial`
- Each type definition specifies: allowed API actions, allowed tools
- Hospital service: reads constitution → instantiates agent with assigned domain + model + generated system prompt
- Agent identity node written to graph on birth: `{agent_id, type, domain, model, status: active, born_at}`
- Agent retirement: status updated to `retired`, optional `[legacy]` claim produced
- Hospital API: `POST /hospital/birth` (admin only), `POST /hospital/retire/{agent_id}` (admin only)

**Out:**
- Autonomous Hospital (Hospital deciding when to birth agents without human trigger)
- Personality system
- Compute budget tracking
- Agent reputation scoring
- Self-improvement loop
- Population management / gap detection (M4)

---

## Tasks

- [ ] **T1** — Seed constitution: write `[constitutional]` claims for `researcher`, `reviewer`, `adversarial` types — API actions + tools per type
- [ ] **T2** — Write failing tests for Hospital birth logic
- [ ] **T3** — Implement constitution reader — queries graph for `[constitutional]` claims, returns agent type registry
- [ ] **T4** — Implement system prompt generator — given type + domain + constitution, produces system prompt via LLM
- [ ] **T5** — Implement agent identity writer — on birth, writes agent node to Graphiti with metadata
- [ ] **T6** — Implement `POST /hospital/birth` — accepts `{type, domain}`, validates against constitution, births agent, returns `agent_id`
- [ ] **T7** — Implement `POST /hospital/retire/{agent_id}` — updates agent status, optionally generates `[legacy]` claim
- [ ] **T8** — Integration test: birth a researcher agent for cs.AI → agent node exists in graph with correct metadata

---

## Definition of Done

- Constitution contains agent type definitions for all 3 MVP types
- Calling `POST /hospital/birth` produces an agent identity node in the graph
- Agent's allowed actions and tools are derived from the constitution, not hardcoded
- Agent retirement writes status update and optional legacy claim
- Tests passing

---

## Dependencies

- M1 complete (constitutional claims, graph, API)
