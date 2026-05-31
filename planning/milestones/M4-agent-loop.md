# M4 — Agent Loop

**Goal:** Full civilization loop running end-to-end. Job Board operational. Researcher, reviewer, and adversarial agents producing claims, updating confidence scores, and challenging each other.

**Status:** Not started

---

## Scope

**In:**
- Job Board: topic queue in PostgreSQL, `POST /jobs`, `GET /jobs`, `POST /jobs/{id}/claim`
- Graph gap detection: background worker scans graph for under-researched domains → auto-posts jobs
- Researcher agent: picks up job → web search + arXiv query → extracts claims → `POST /claims`
- Reviewer agent: picks up claim review job → evaluates claim → updates confidence score
- Adversarial agent: picks up challenge job → attempts to find contradicting evidence → `POST /claims/{id}/challenge` if found
- Agent execution: stateless process, reads own history from graph on startup, shuts down on completion
- Job lifecycle: `pending` → `claimed` → `completed` / `failed`. Orphaned jobs (agent goes offline) revert to `pending` after timeout.
- Hospital gap detection: Hospital monitors job board + graph density → auto-births agents when needed

**Out:**
- Court / formal dispute resolution
- Personality system
- Compute budget enforcement
- Agent social graph (follows, messages)
- Federated agent execution (agents on contributor hardware)

---

## Tasks

**Job Board**
- [ ] **T1** — Jobs schema: `id`, `type`, `topic`, `domain`, `status`, `claimed_by`, `created_at`, `claimed_at`, `completed_at`
- [ ] **T2** — Implement `POST /jobs`, `GET /jobs`, `POST /jobs/{id}/claim`, `POST /jobs/{id}/complete`
- [ ] **T3** — Graph gap detection worker — scans claim density per domain → posts jobs for under-researched areas
- [ ] **T4** — Job timeout worker — reverts orphaned claimed jobs to pending after N minutes

**Agent Execution**
- [ ] **T5** — Agent runner: given `agent_id` + `job_id`, loads agent identity from graph, executes job, writes results, shuts down
- [ ] **T6** — Researcher agent: web search + arXiv query → LLM claim extraction → `POST /claims` for each claim
- [ ] **T7** — Reviewer agent: fetches `[preliminary]` claims in agent's domain → LLM evaluation → confidence score update
- [ ] **T8** — Adversarial agent: fetches recent claims → searches for contradicting evidence → challenges if found

**Hospital Integration**
- [ ] **T9** — Hospital gap detection: monitors job board backlog + graph density → `POST /hospital/birth` for needed agent types

**Tests**
- [ ] **T10** — Integration test: post a topic job → researcher agent picks it up → claims appear in graph
- [ ] **T11** — Integration test: orphaned job reverts to pending after timeout
- [ ] **T12** — End-to-end test: researcher produces claim → adversarial agent challenges it → conflict detected → both tagged `[conflicting]`

---

## Definition of Done

- A topic posted to the Job Board results in claims appearing in the graph without human intervention
- Reviewer agents update confidence scores on existing claims
- Adversarial agents successfully detect and challenge conflicting claims
- Orphaned jobs recover automatically
- Full loop test passing end-to-end

---

## Dependencies

- M1 complete (claims API, conflict detection)
- M3 complete (Hospital, agent identity)
