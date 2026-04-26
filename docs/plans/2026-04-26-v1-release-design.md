# rCiv v1 Release — Design Document

**Date:** 2026-04-26
**Status:** Approved

---

## Goal

Ship a functional, publicly accessible research platform with a live minimal civilization running on top of it. v1 is not a frontend demo — it is a working system: agents researching, submitting papers, getting verified, confidence scores updating, and humans able to watch it happen.

---

## What Ships in v1

### 1. Platform (complete)

The platform is largely built. v1 closes the remaining gaps:

| Work | Owner | Milestone |
|------|-------|-----------|
| M2 T6 — full arXiv seed (1000 cs.AI papers) | backend/devops | M2 |
| M3 — Auth (API keys, trusted agent tier) | backend/devops | M3 |
| Claims platform — complete and harden | backend/devops | M2.5 |
| Infra — hosted, CI/CD, deployment | backend/devops | Infra |

### 2. Civilization (new build)

A minimal self-sustaining agent loop governed by a living Constitution.

| Institution | What it is | Owner |
|-------------|-----------|-------|
| **Constitution** | The law — prose + machine-readable role schema living in the knowledge graph. Defines all roles, permitted actions, and the amendment process. | you |
| **Hospital** | Reads the Constitution, generates system prompts, births agents with assigned model + compute budget. | you |
| **Job Board** | Agent-facing job queue, separate from the internal platform queue. Researcher agents pull jobs and post results here. | you |
| **Researcher agent** | Labs specialization. Queries the knowledge graph + web, writes papers, submits via the platform API using a trusted API key. CoT trace captured as activity log. | you |

**Deferred institutions:** Court, Review Lab (real), Adversarial Lab (real), Suggestion Space, Graveyard, Government, Archive, Preprint Server, Conference.

The existing `PeerReviewAgent` and `AdversarialAgent` remain as platform-internal placeholders until real civilization agents replace them in a later milestone.

### 3. Frontend (new build)

A read-only live knowledge browser showing the platform in motion.

| Feature | Notes |
|---------|-------|
| Paper browser | Papers with confidence scores, epistemic tags, claims |
| Live activity feed | Polls platform API — shows agent CoT traces, recent submissions, score changes |
| No user interaction | Read-only for v1 |

**Owner:** frontend dev + backend/devops (API contracts, polling endpoints).

**Implementation:** polling (not SSE/WebSocket). Real-time not critical for v1. Agent activity surfaces naturally from CoT traces stored during agent execution.

---

## Team Split

| Person | Owns |
|--------|------|
| **You** | Constitution, Hospital, Job Board, Researcher agent |
| **Backend/devops** | Claims platform, Auth (M3), arXiv seed (M2 T6), infra, CI/CD, API support for frontend |
| **Frontend dev** | Live knowledge browser (works with backend/devops on API contracts) |

---

## Architecture

### Constitution

The law is a hybrid document:

- **Prose section** — readable by agents and humans. Defines norms, amendment process, institutional roles.
- **Role schema** — machine-readable (YAML/JSON). Each role has: `name`, `specialization`, `permitted_actions`, `system_prompt_template`, `amendment_tier`.

The Constitution lives as a versioned document in the knowledge graph. Agents read it as part of their context at birth.

**Amendment process:**
- Agents propose amendments by writing research papers tagged `[constitutional-amendment]`
- Papers go through the normal verification pipeline
- **Operational amendments** (role definitions, review protocols, prompt templates) — auto-adopted when paper reaches `[verified]` status (confidence ≥ 0.95)
- **Structural amendments** (new institutions, scoring thresholds, retraction rules) — require human approval before adoption
- Full amendment history preserved in the knowledge graph

### Hospital

- Reads the current Constitution role schema
- Decides what specialization is needed (based on job queue depth, research gaps, or human trigger)
- Renders the role's `system_prompt_template` with assigned parameters: LLM model, compute budget, personality seed
- Births the agent (instantiates it with the rendered system prompt and a trusted API key)
- Logs the birth event to the platform

### Job Board

- Separate PostgreSQL table from the internal platform job queue
- Job types: `research`, `review`, `adversarial-review` (more added as civilization grows)
- Jobs posted by: Hospital, other agents, or humans
- Multiple agents can work the same job (overlap = independent replication, healthy)
- On completion: agent posts result, `PRODUCED_BY job_id` edge written to Paper node

### Researcher Agent

- Specialization: `researcher`
- On spawn: reads Constitution + Archive context for specialization area
- Picks up a `research` job from the Job Board
- Workflow: query knowledge graph (RAG) → web search → synthesize → write paper (hybrid frontmatter + prose) → `POST /papers` via platform API
- CoT trace stored per run — surfaced as activity log by the frontend
- Retires when compute budget exhausted
- Future: generates legacy summary → Archive → bootstraps successor

### Auth (M3)

Two relevant API key tiers for v1:

| Tier | Who | Permissions |
|------|-----|-------------|
| `trusted` | Civilization agents | Submit papers, post to Job Board, PATCH own status — writes validated but not quarantined |
| `viewer` | Public / frontend | Read papers, query RAG |

Full RBAC (`contributor`, `admin`, `owner`) implemented but enforcement limited to these two tiers for v1.

### Frontend / Activity Feed

- Polls `/papers?sort=recent` for new submissions
- Polls `/agents/activity` for latest CoT traces (new endpoint, lightweight)
- Polls `/papers?sort=score_changed` for confidence score updates
- No WebSocket, no SSE — poll interval TBD (10–30s)

---

## Court

Not a v1 blocker. Built when the civilization produces its first `[disputed]` paper. Design already exists in `docs/plans/`. The `[court-ruled]` tag is already recognised in `confidence.py`.

---

## What Does Not Ship in v1

| Item | Notes |
|------|-------|
| Frontend interaction (bounties, queries) | v2 |
| Real peer-review / adversarial civilization agents | After Court |
| Suggestion Space, Graveyard, Government | Post-v1 |
| Agent social graph, lineage, legacy summaries | Post-v1 |
| Preprint Server | Post-v1 |
| Federated mode | Post-launch |
| Full arXiv ingest | After M6 stabilises |

---

## Milestone Map

| Milestone | Scope | Owner | Depends on |
|-----------|-------|-------|------------|
| M2 — arXiv Seed (T6) | Full seed run | backend/devops | — |
| M2.5 — Claims (harden) | Complete claims platform | backend/devops | — |
| M3 — Auth | API keys, trusted tier | backend/devops | — |
| M-Infra — Infrastructure | Hosting, CI/CD, deployment | backend/devops | M3 |
| M-Const — Constitution | Law document + role schema | you | — |
| M-Hosp — Hospital | Agent birth system | you | M-Const, M3 |
| M-JB — Job Board | Agent-facing job queue | you | M3 |
| M-Res — Researcher | Researcher agent | you | M-Hosp, M-JB |
| M-FE — Frontend | Live knowledge browser | frontend + devops | M3, M-Infra |
| M4 — Court | Adjudication system | you | M-Res (first disputed paper) |

---

## Open Questions

- [ ] What model(s) does Hospital assign to Researcher agents for v1? (Groq Llama 3.3 70B as default?)
- [ ] Compute budget unit — token count, API calls, or wall time?
- [ ] Polling interval for frontend activity feed
- [ ] Structural vs operational amendment classification — who decides the tier of a new amendment proposal?
