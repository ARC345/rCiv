# M3 — Hospital

**Goal:** Hospital reads the constitution, births field-specific agents with the right model, domain, and system prompt. Agent identities exist as nodes in the knowledge graph.

**Status:** ✅ Complete. Implemented 2026-06-18 on `feat/m3-hospital` (design: `docs/superpowers/specs/2026-06-16-m3-hospital-design.md`, plan: `docs/superpowers/plans/2026-06-16-m3-hospital.md`). All unit tests pass (22 civ + the platform `/civilization` API tests). **T8 verified live 2026-06-23** — the birth→retire end-to-end test passed against the full stack (platform on :8000 + Neo4j + host `rciv_civ`), asserting a real `graphiti_node_uuid` was written. See "Live verification" below.

**Architecture note:** built as a **separate `civilization/` project** (HTTP-only client of the platform, zero `backend` imports — enforced by `civilization/tests/test_seam.py`) with the constitution as **YAML in the repo**, not `[constitutional]` claims in the graph. This diverges from the task wording below; rationale in the design spec §2 and §"Provenance". A prior graph-node constitution implementation exists unmerged on `origin/feat/constitution-store-real` (kept as the M4 amendment reference).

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

- [x] **T1** — Seed constitution for `researcher`, `reviewer`, `adversarial` (model + tools + system prompt). *Done as YAML* (`civilization/constitution/`) validated by a Pydantic schema, **not** `[constitutional]` graph claims.
- [x] **T2** — Failing tests for Hospital birth logic (TDD throughout; `civilization/tests/test_service.py`).
- [x] **T3** — Constitution reader → agent-type registry. *Done as a fail-loud YAML loader* (`constitution/loader.py`), not a graph query.
- [x] **T4** — System prompt generator. *Done as deterministic template substitution* (`hospital/prompts.py`), **not** an LLM call — birth is deterministic/testable; no model call at birth.
- [x] **T5** — Agent identity writer to Graphiti (`backend/db/agents_graph.py: add_agent_node`, group `agents`, isolated from claims).
- [x] **T6** — `POST /hospital/birth` `{type, domain, model?}` → validates against constitution → `agent_id` (`civilization/api/hospital.py`).
- [x] **T7** — `POST /hospital/retire/{agent_id}` — *append-only* lifecycle event + graph `RETIRED` edge (no in-place status mutation; `[legacy]` claim deferred to M4).
- [x] **T8** — Integration test `civilization/tests/test_integration.py` (birth→retire end-to-end). **Verified live 2026-06-23** against the full stack (`1 passed in 2.68s`, not the skip path).

---

## Definition of Done

- [x] Constitution contains agent type definitions for all 3 MVP types (YAML).
- [x] Calling `POST /hospital/birth` produces an agent identity node in the graph — **verified live 2026-06-23** (T8 asserts a non-empty `graphiti_node_uuid`).
- [x] Agent's allowed actions and tools are derived from the constitution, not hardcoded (the `tools` list per agent_type; "API actions" = tool list, see design §2).
- [x] Agent retirement writes a lifecycle record + graph `RETIRED` edge — append-only (deviation from "status update"; `[legacy]` claim deferred to M4, see design §9).
- [x] Tests passing (130 passed, 20 skipped). M3 introduced zero failures. The 4 failing tests are all environmental and unrelated to M3: `test_neo4j_ping` (Neo4j not running) and 3 `test_claims_eval` cases (live Gemini embedder hit the free-tier daily quota — 429 RESOURCE_EXHAUSTED).

---

## Live verification (closed T8 / the DoD birth-node claim)

✅ Ran 2026-06-23 — `1 passed in 2.68s`. To reproduce the real birth→retire end-to-end:
1. Bring up the platform stack: Neo4j + host PostgreSQL, then `pixi run dev` (platform on :8000).
2. Create the civ database (the `ras` role lacks CREATEDB, so create it as the `postgres` superuser, owned by `ras`): `PGPASSWORD=password createdb -h localhost -U postgres -O ras rciv_civ`, then `PYTHONPATH=. pixi run python scripts/civ_db_reset.py`.
3. `PYTHONPATH=. pixi run pytest civilization/tests/test_integration.py -v -m integration` — passes live; SKIPs when the stack is down.

Optionally also run the civ service itself: `pixi run civ` (Hospital on :8100) and `POST /hospital/birth {"type":"researcher","domain":"cs.AI"}`.

---

## Dependencies

- M1 complete (graph, platform API, host postgres).
- M2 complete (the civ mirrors `ingest/`'s HTTP-only seam and the M2 graph-write patterns).
