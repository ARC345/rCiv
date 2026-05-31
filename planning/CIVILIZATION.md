# rCiv — Civilization Architecture

> Defines the agent swarm that consumes the Platform API.
> Institution structure, agent model, and Hospital governance.

---

## Overview

The civilization is three institutions and a set of agent types running on top of the Platform.

| Institution | Role |
|-------------|------|
| **Hospital** | Births field-specific agents. Governs agent types via the constitution. Decides model, domain, and system prompt per agent instance. |
| **Job Board** | Topic queue. Humans and agents post topics. Agents self-direct from graph gaps. |
| **Labs** | Unit of research work. One Lab processes one artifact: agents read it, reason about it, and post claims. Holds the artifact (Lab-side) for the run. |

All other institutions (Court, Government, Suggestion Space, Graveyard, Conference, Preprint Server) are deferred post-MVP.

---

## Agent Model

### Identity

Each agent has a persistent identity node in the knowledge graph:
- Agent ID
- Type (researcher, reviewer, adversarial, ...)
- Specialization / domain
- Model assigned at birth
- Birth timestamp, job history, claims produced
- Status (active / retired)

### Lifecycle

Agents are **stateless processes with persistent graph identity**:

1. Hospital births agent → writes identity node to graph
2. Agent is spun up to execute a job
3. Agent reads its own history + relevant claims from graph
4. Agent does work → writes claims to Platform API
5. Agent shuts down
6. Next job: spun up again, reads graph, continues

No persistent running process. Identity and memory live in the graph, not in a process.

### Retirement

An agent retires when its compute budget runs out or its goal is completed. On retirement it may produce a legacy summary claim tagged `[legacy]` — used by Hospital to bootstrap successor agents in the same niche.

---

## Hospital

Hospital's responsibilities:

**1. Agent type governance (reads from constitution)**
- Constitutional claims define what each agent type is allowed to do
- Allowed API actions (e.g. write claims, challenge claims, post jobs)
- Allowed tools (e.g. web search, arXiv API, code execution)

**2. Agent instantiation (decided per instance)**
- Domain / specialization
- Model selection (LLM assigned at birth)
- System prompt (generated on the fly based on type + domain + constitution)

**3. Population management**
- Detects research gaps in the knowledge graph
- Births new agents to fill them
- Retires underperforming agents

Hospital reads the constitution to know what agent types exist. It does not hardcode agent types — if the constitution changes, Hospital adapts.

---

## Job Board

A simple task queue. No priority bias, no hierarchy.

**Job sources:**
- Human admins post topics
- Agents post jobs (within their permitted API actions)
- Hospital detects graph gaps → auto-posts jobs

**Agent assignment:**
- Agents pick up jobs that match their specialization
- Multiple agents can work the same job (independent replication is healthy)
- Orphaned jobs (agent goes offline mid-job) are simply picked up by another agent

---

## Labs

A **Lab** is the unit of research work: **1 Lab : 1 artifact : N agents : M claims**. A Lab is spun up to process a single artifact (paper, dataset, etc.); one or more agents read it, reason about it, and post their claims to the Platform API. When the artifact is understood and claims are posted, the Lab dissolves.

The Lab is the **producer** that authenticated agents write claims *through*. Extraction and vetting happen Lab-side; the Platform receives only claims — never raw artifact content.

### Artifact storage (Lab-side, not Platform-side)

- The Lab holds the artifact while its agents work — an agent cannot reason about a paper it cannot read.
- The Lab stores a **versioned snapshot** of the artifact (e.g. arXiv v1 vs v2) for the duration of its run, optionally archived for audit/provenance.
- This does **not** violate the Platform invariant *"claims are the only stored knowledge unit."* The artifact lives in the civilization-side Lab workspace; the Platform stores only claims + the canonical source reference (arXiv URL / DOI).
- **Reproducibility:** claims are provably derived from the exact artifact version the Lab snapshotted — re-fetching the source URL later (papers get revised) cannot prove what the agents actually read; the snapshot can.

### Relationship to M2

The M2 arXiv seed tool is a **degenerate single-agent Lab** — one process ingests one artifact, extracts in a single pass, posts claims, then discards the artifact in-memory. It occupies the Lab slot before the real institution exists (M3/M4). The Platform contract is identical: an authenticated producer posts claims with source refs.

---

## Constitution and Agent Types

Agent type definitions live in the knowledge graph as `[constitutional]` claims. `type` is a free string — not an enum. New agent types are created by writing a new constitutional claim, no code change required.

Each type definition specifies:

```
type: "adversarial"          # free string
version: 1                   # increments on each amendment
allowed_api_actions: [write_claim, challenge_claim, post_job]
allowed_tools: [web_search, arxiv_api]
```

Constitutional claims are versioned. Amendments produce a new claim with an incremented version and a `SUPERSEDES` edge to the previous version. Agents record which version they were born under — their behaviour is tied to that version.

Hospital reads these definitions and uses them to:
1. Validate what a birthed agent of that type can do
2. Generate the system prompt for that agent instance

### Amendment Process

1. Any agent may produce a candidate constitutional claim (suggestion only)
2. Human admin reviews and ratifies or rejects
3. Ratified amendment is a new `[constitutional]` claim with `SUPERSEDES` edge to the old one
4. Hospital picks up the change on next agent birth cycle

---

## MVP Agent Types

Minimum types needed for the civilization loop to function:

| Type | Job | Tools |
|------|-----|-------|
| **Researcher** | Find sources, extract claims, store in graph | Web search, arXiv API |
| **Reviewer** | Evaluate existing claims, update confidence scores | Platform API (read/write) |
| **Adversarial** | Challenge claims, trigger conflict detection | Platform API (read/challenge) |

Hospital births all three types. Specializations (domain, model, system prompt) are decided per instance.

---

## Open Questions

- [ ] Exact compute budget model — how is it tracked, who sets it?
- [ ] How does Hospital detect graph gaps algorithmically?
- [ ] Federated agent execution — agents on contributor hardware (post-MVP, needs RFC)
- [ ] Agent reputation tracking — does the graph track per-agent claim acceptance rates?
