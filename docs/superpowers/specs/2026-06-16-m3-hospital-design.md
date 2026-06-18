# M3 — Hospital Design Spec

**Date:** 2026-06-16
**Milestone:** M3 — Hospital (`planning/milestones/M3-hospital.md`)

## Overview

The Hospital births field-specific agents from a YAML **Constitution**: it resolves an
agent type + domain into a model assignment and a rendered system prompt, records the
agent in its own operational database, and writes an agent **identity node** into the
platform's knowledge graph via a privileged HTTP endpoint.

The civilization is a **separate project** that happens to live in this repo for now.
It is built as if it were already an external service: its own package, its own process,
its own database, and **only HTTP** between it and the platform. When the platform is
later extracted to its own repo, `civilization/` lifts out unchanged. This mirrors the
existing `ingest/` seam, which has zero `backend` imports.

**M3 scope is Hospital only.** No agent execution (M4 runtime), no banking, no amendment
pipeline. Those are declared in the Constitution where forward-compatibility is cheap, but
nothing enforces or executes them in M3.

---

## 1. Layout & Seam

```
rCiv/
  backend/                      # platform — owns Graphiti/Neo4j + platform postgres
    api/civilization.py         # NEW: privileged agent-identity endpoints
    db/agents_graph.py          # NEW: EntityNode write/retire for Agent nodes
  civilization/                 # NEW — zero backend imports; future separate repo
    constitution/
      constitution.yaml         # preamble, agent_rights, amendment_classes (declared)
      tools.yaml                # tool descriptors (declarative in M3; runtime is M4)
      agent_types/
        researcher.yaml
        reviewer.yaml
        adversarial.yaml
      schema.py                 # Pydantic — source of truth for valid YAML shape
      loader.py                 # load + validate all YAML → ConstitutionConfig (fail loud)
    hospital/
      service.py                # birth / retire logic
      prompts.py                # deterministic template substitution
    api/
      app.py                    # FastAPI app (civ process, port 8100)
      hospital.py               # POST /hospital/birth, POST /hospital/retire/{id}
      constitution.py           # GET /constitution (read-only view)
    db.py                       # psycopg3 pool → rciv_civ database
    platform_client.py          # httpx client for the platform API (ingest/client.py pattern)
    config.py                   # settings from env / .env — never imports backend
    tests/
```

**Hard rule (CI-enforceable):** `civilization/` never imports `backend`, and never opens a
Neo4j or platform-postgres connection. All graph access goes through `platform_client`. A
unit test greps the tree for `import backend` / `from backend` and fails on any hit — the
same guarantee `ingest/config.py` documents.

**Two processes in dev:** platform on `:8000` (`pixi run dev`), civ on `:8100`
(`pixi run civ`). The civ reaches the platform at `PLATFORM_URL` (default
`http://localhost:8000`).

---

## 2. Constitution

YAML is the source of truth. Structured config (tool lists, prompts, model assignments) is
fragile as free-text claims; YAML is testable, diffable, and an amendment is just a file
diff. Agents and humans read the live Constitution through `GET /constitution`.

### `constitution.yaml`

```yaml
preamble: |
  The RAS Civilization is a self-governing agent society that produces verified
  research. Agents are born for a single specialization and retire when their
  goal is met or their run ends.

agent_rights:
  - agents may query the knowledge graph
  - agents may not modify the Constitution directly
  - agents may propose amendments through the paper pipeline

# Declared for forward-compat (April spec). NOTHING enforces these in M3 —
# the amendment pipeline is M4+.
amendment_classes:
  structural:
    min_confidence: 0.85
    requires_adversarial: true
    requires_human_approval: true
  operational:
    min_confidence: 0.60
    requires_adversarial: false
    requires_human_approval: false
```

### `agent_types/researcher.yaml` (same shape for reviewer / adversarial)

```yaml
name: researcher
description: "Synthesizes knowledge and writes research papers"

model:
  value: groq/llama-3.3-70b-versatile     # default brain; birth request may override
  amendment_class: operational

system_prompt:
  value: |
    You are a Researcher agent in the RAS Civilization.
    Domain: {{ domain }}

    Constitution:
    {{ constitution_section }}

    Synthesize knowledge in your domain and produce well-supported claims.
  amendment_class: operational

tools:                                     # declarative in M3 (validated, not executed)
  value: [query_knowledge_graph, submit_claim, get_job, complete_job]
  amendment_class: operational
```

### `tools.yaml`

Name → platform endpoint descriptor. **Declarative only in M3**: the loader validates that
every tool name referenced by an agent type exists here. The HTTP-tool runtime that
actually invokes them is M4.

```yaml
tools:
  query_knowledge_graph: { method: POST, endpoint: /query,  description: "Search the graph" }
  submit_claim:          { method: POST, endpoint: /claims, description: "Submit a claim" }
  get_job:               { method: GET,  endpoint: /civilization/jobs/next, description: "Claim next job" }
  complete_job:          { method: POST, endpoint: /civilization/jobs/{job_id}/complete, description: "Complete a job" }
```

### `schema.py` (Pydantic — validation source of truth)

```python
from enum import Enum
from typing import Generic, TypeVar
from pydantic import BaseModel

T = TypeVar("T")

class AmendmentClass(str, Enum):
    structural = "structural"
    operational = "operational"

class Field(BaseModel, Generic[T]):
    value: T
    amendment_class: AmendmentClass

class ToolConfig(BaseModel):
    method: str
    endpoint: str
    description: str

class AgentTypeConfig(BaseModel):
    name: str
    description: str
    model: Field[str]
    system_prompt: Field[str]
    tools: Field[list[str]]          # every name must exist in tools.yaml

class AmendmentClassConfig(BaseModel):
    min_confidence: float
    requires_adversarial: bool
    requires_human_approval: bool

class ConstitutionConfig(BaseModel):
    preamble: str
    agent_rights: list[str]
    amendment_classes: dict[str, AmendmentClassConfig]
    agent_types: dict[str, AgentTypeConfig]
    tools: dict[str, ToolConfig]
```

**Loader fails loud.** Unknown YAML field, a tool name referenced by an agent type but
missing from `tools.yaml`, or a missing file → raise on load. A malformed Constitution
must never half-load.

### Deltas from the 2026-04-28 civilization-agents spec (YAGNI cuts for M3)

- **No `institutions/*.yaml`.** The Hospital does not need a self-description to birth
  agents; institution config is added when the event harness exists (M4).
- **No triggers, no banking fields, no amendment runtime.** Declared in `constitution.yaml`
  only so the shape is forward-compatible.
- **`model` field added** to agent types — the April spec omitted it; the milestone
  requires a model assignment at birth.
- **"Allowed API actions" = the tool list.** The milestone DoD lists "allowed API actions"
  and "allowed tools" separately. The spec represents both with the single `tools` field:
  each name resolves through `tools.yaml` to a `{method, endpoint}` descriptor, so the tool
  list *is* the set of allowed API actions. The DoD item is satisfied, not dropped.

### Provenance & prior work

A prior, unmerged implementation of the constitution exists on
`origin/feat/constitution-store-real` (design: `docs/superpowers/specs/2026-04-29-constitution-design.md`),
storing the constitution as Graphiti Episodic nodes inside the platform and amending it
through the paper pipeline. We deliberately diverge — YAML-in-repo in the separate `civilization/`
project — because the constitution must not couple the civ to the platform's graph (the civ
is a separate project, platform extraction is planned). Two things are carried across:
its **content** (preamble mission statement and agent role/behaviour, ported into the YAML
above), and its **amendment pipeline** (`backend/constitution/amend.py`, `pending_amendments`
table, `auto`/`human` adoption tiers) — kept as the **reference design for M4 amendments**,
where the harness applies a validated diff to the YAML instead of ingesting a graph episode.
YAML-as-source-of-truth does not preclude pipeline-driven amendments.

---

## 3. Hospital Logic

### Prompt rendering (deterministic — no LLM at birth)

```python
# civilization/hospital/prompts.py
def render_constitution_section(config: ConstitutionConfig) -> str:
    """Deterministic summary slotted into every newborn prompt: the preamble plus a
    bulleted list of agent rights. No model call — testable byte-for-byte."""
    rights = "\n".join(f"- {r}" for r in config.agent_rights)
    return f"{config.preamble}\nAgent rights:\n{rights}"

def render_system_prompt(agent_type: AgentTypeConfig, domain: str, section: str) -> str:
    return (
        agent_type.system_prompt.value
        .replace("{{ domain }}", domain)
        .replace("{{ constitution_section }}", section)
    )
```

### Birth — graph node first, then commit the row

The platform graph write is the failure-prone step (network + embedder). To avoid an
orphan agent row with no identity node, **write the graph node first; insert the postgres
row only after the platform confirms.** If the graph write fails, nothing is persisted and
the caller gets a 502 — birth is atomic from the caller's view.

```python
# civilization/hospital/service.py
async def birth_agent(type: str, domain: str, model: str | None, client: PlatformClient) -> str:
    config = load_constitution()
    agent_type = config.agent_types.get(type)
    if agent_type is None:
        raise ValueError(f"agent type '{type}' not in constitution")

    resolved_model = model or agent_type.model.value
    section = render_constitution_section(config)
    prompt = render_system_prompt(agent_type, domain, section)
    agent_id = uuid4()

    # 1. Identity node into the platform graph (raises -> nothing persisted)
    await client.write_agent_identity(
        agent_id=str(agent_id), type=type, domain=domain, model=resolved_model
    )

    # 2. Commit operational row + lifecycle event (psycopg3)
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO agents (id, type, domain, model, system_prompt) "
            "VALUES (%s, %s, %s, %s, %s)",
            (agent_id, type, domain, resolved_model, prompt),
        )
        await conn.execute(
            "INSERT INTO agent_lifecycle (agent_id, event) VALUES (%s, 'born')",
            (agent_id,),
        )
        await conn.commit()          # pool is NOT autocommit (init.py only) — must commit
    return str(agent_id)
```

### Retire — append-only, never mutate

```python
async def retire_agent(agent_id: str, legacy_summary: str | None, client: PlatformClient) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO agent_lifecycle (agent_id, event, details) "
            "VALUES (%s, 'retired', %s)",
            (agent_id, Jsonb({"legacy_summary": legacy_summary})),
        )
        await conn.commit()          # pool is NOT autocommit — must commit
    await client.retire_agent_identity(agent_id, legacy_summary=legacy_summary)
```

The agent's current status is **derived** from `agent_lifecycle` (latest event), never
stored as a mutable column — the same append-only discipline the platform uses for claim
merges/tombstones.

---

## 4. Civ Database (`rciv_civ`)

Separate database on the existing host systemd PostgreSQL (not the docker container, which
is empty). Append-only — no row is ever updated in place.

```sql
CREATE DATABASE rciv_civ;

-- Immutable birth record
CREATE TABLE agents (
    id            UUID PRIMARY KEY,
    type          TEXT NOT NULL,                 -- researcher | reviewer | adversarial
    domain        TEXT NOT NULL,                 -- cs.AI, etc.
    model         TEXT NOT NULL,                 -- groq/llama-3.3-70b-versatile, etc.
    system_prompt TEXT NOT NULL,                 -- rendered at birth, frozen
    born_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only lifecycle log; current status = latest event for an agent
CREATE TABLE agent_lifecycle (
    id         BIGSERIAL PRIMARY KEY,
    agent_id   UUID NOT NULL REFERENCES agents(id),
    event      TEXT NOT NULL,                    -- 'born' | 'retired'
    details    JSONB,                            -- {legacy_summary, reason, ...}
    timestamp  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

No `agent_budgets` table — banking is M4. Adding it now would be dead code.

---

## 5. Platform Side — Privileged Endpoints

New router `backend/api/civilization.py`, registered in `main.py` alongside the others.
Agent identity nodes follow the **real Graphiti pattern** used by `add_claim_node`
(`backend/db/claims_graph.py:23`): build an `EntityNode`, generate the name embedding, then
`save(graphiti.driver)`. There is no `write_node` / `update_node_property` helper — those do
not exist and must not be invented.

```python
# backend/db/agents_graph.py
from graphiti_core.nodes import EntityNode

AGENT_GROUP_ID = "agents"          # isolates agent nodes from the "claims" group

async def add_agent_node(graphiti, agent_id, type, domain, model) -> str | None:
    now = datetime.now(timezone.utc)
    node = EntityNode(
        name=f"{type}:{domain}",
        labels=["Agent", type],
        summary=f"{type} agent for {domain} ({model})",
        attributes={
            "agent_id": agent_id, "type": type, "domain": domain,
            "model": model, "status": "active", "born_at": now.isoformat(),
        },
        group_id=AGENT_GROUP_ID,
        created_at=now,
    )
    try:
        await node.generate_name_embedding(graphiti.embedder)
        await node.save(graphiti.driver)
        return str(node.uuid)
    except Exception as e:
        logger.error("add_agent_node failed for %s: %s", agent_id, e)
        return None
```

### Retirement in the graph is append-only, not a mutation

Graphiti is the system's git-like layer — CLAUDE.md: *history preserved, not overwritten.*
Retirement therefore **does not mutate the Agent node's `status` attribute in place.**
Instead it appends a `RETIRED` edge from the agent node to itself, carrying `retired_at`
and the optional legacy summary, leaving the birth state intact.

**Authoritative status lives in the civ, not the graph.** There is no temporal-read
precedent anywhere in the backend (no edge-invalidation / `invalid_at` reads exist — the
real `add_stance_edge` just `save()`s a forward edge). So "is this agent active?" is
answered by the civ's append-only `agent_lifecycle` table (latest event per agent), which
§3 already designates as the source of truth. The graph `RETIRED` edge is **traceability
only** — it lets graph-side consumers (M4 agent-identity reads) see retirement without a
round-trip to the civ DB. It mirrors `add_stance_edge` exactly:

```python
# backend/db/agents_graph.py
from graphiti_core.edges import EntityEdge

async def add_retirement_edge(graphiti, agent_node_uuid, legacy_summary) -> bool:
    now = datetime.now(timezone.utc)
    edge = EntityEdge(
        name="RETIRED",
        fact=f"agent {agent_node_uuid} retired" + (f": {legacy_summary}" if legacy_summary else ""),
        source_node_uuid=agent_node_uuid,
        target_node_uuid=agent_node_uuid,        # self-edge: a lifecycle marker, not a relation
        group_id=AGENT_GROUP_ID,
        created_at=now,
        attributes={"retired_at": now.isoformat(), "legacy_summary": legacy_summary},
    )
    try:
        await edge.generate_embedding(graphiti.embedder)   # Neo4j null-vector crash otherwise
        await edge.save(graphiti.driver)
        return True
    except Exception as e:
        logger.error("add_retirement_edge for %s failed: %s", agent_node_uuid, e)
        return False
```

**Implemented refinement (supersedes this paragraph):** the civ stores the `graphiti_node_uuid`
returned at birth on its `agents` row (mirroring `claims.graphiti_node_uuid`) and passes
*that node UUID* to the retire endpoint (`POST /civilization/agents/{node_uuid}/retire`) —
so the platform never has to resolve `agent_id` → node or carry `attributes.agent_id` for
lookup. The original "platform resolves agent_id" approach below is kept for context only.

```python
# backend/api/civilization.py  (sketch)
# router = APIRouter(prefix="/civilization", tags=["civilization"])  — registered in main.py
# so the paths below resolve to /civilization/agents and /civilization/agents/{id}/retire,
# matching the /civilization/* prefix used by the job tools in tools.yaml. (These are
# privileged platform endpoints, not agent tools, so they have no tools.yaml entry.)
@router.post("/agents", status_code=201)          # privileged — admin-only (see §7)
async def write_agent_identity(agent: AgentIdentity):
    uuid = await add_agent_node(get_graphiti(), agent.agent_id, agent.type,
                                agent.domain, agent.model)
    if uuid is None:
        raise HTTPException(502, "graph write failed")   # fail loud — civ rolls back
    return {"node_uuid": uuid}

@router.post("/agents/{agent_id}/retire")
async def retire_agent_identity(agent_id: str, body: RetireBody):
    ok = await add_retirement_edge(get_graphiti(), agent_id, body.legacy_summary)
    if not ok:
        raise HTTPException(502, "graph retirement write failed")
    return {"agent_id": agent_id}
```

The 502 on graph failure is what lets the civ's birth stay atomic (§3): the row is only
committed after this endpoint returns 201.

---

## 6. API Surface

**Civ process (`:8100`)**
- `POST /hospital/birth` — `{type, domain, model?}` → validate against Constitution →
  `{agent_id}`. 422 on unknown type; 502 if the platform graph write fails.
- `POST /hospital/retire/{agent_id}` — `{legacy_summary?}` → appends lifecycle event +
  graph retirement edge.
- `GET /constitution` — read-only rendered view of the loaded Constitution.

**Platform process (`:8000`)**
- `POST /civilization/agents` — privileged; writes the Agent identity node.
- `POST /civilization/agents/{agent_id}/retire` — privileged; writes the retirement edge.

---

## 7. Known Risks & Deferrals

- **Auth deferral now has teeth.** `/civilization/agents` is the first endpoint that lets an
  external service inject nodes into the knowledge graph. Open claim submission is arguably
  acceptable; unauthenticated graph-node injection from the (future-separate) civ is not.
  M3 keeps the documented M3-auth deferral, but this endpoint is flagged as the concrete
  trigger for adding a shared secret / privileged-key check **before the repo split**.
- **Two-write consistency (not fully atomic).** Birth does graph-write-then-row-commit so a
  graph *failure* persists nothing — the common failure (embedder/network) is handled. The
  residual window is a **process crash between the two steps**, leaving an Agent node with
  no civ row. This is tolerated for M3, not eliminated, on two grounds: (a) the node is
  written to `AGENT_GROUP_ID`, isolated from the `claims` group that `/query` searches, so
  an orphan never surfaces in any M3 query path; (b) it carries `attributes.agent_id`, so an
  M4 reconciliation pass can find Agent nodes with no corresponding civ row. Graph-first is
  chosen over row-first because a committed row with no node is the *worse* orphan — it would
  report an active agent the graph has no identity for. M4's job-queue-backed lifecycle
  closes the window properly.
- **No idempotency key on birth.** Birth is inherently a create; a retried POST makes a
  second agent. M3 accepts this. If it bites, add a client-supplied idempotency key.

---

## 8. Testing

- **Loader:** valid Constitution loads; unknown field, missing file, and a tool name absent
  from `tools.yaml` each raise.
- **Prompt rendering:** byte-for-byte assertion on `render_system_prompt` output (no LLM →
  deterministic).
- **Birth (mocked platform client):** unknown type → 422; happy path inserts one `agents`
  row + one `born` lifecycle event and calls the client once; platform 502 → nothing
  persisted (row count unchanged).
- **Retire:** appends a `retired` event; status derivation returns `retired`.
- **Seam lint:** grep test asserts no `import backend` anywhere under `civilization/`.
- **Integration (T8):** birth a researcher for cs.AI against a live platform → Agent node
  exists in the graph with correct attributes.

---

## 9. Definition of Done (from milestone)

- Constitution contains `researcher`, `reviewer`, `adversarial` with tools + model + prompt.
- `POST /hospital/birth` produces an Agent identity node in the platform graph.
- Allowed tools + model derive from the Constitution, not hardcoded Python.
- Retirement appends a lifecycle event and a graph `RETIRED` edge.
- Tests passing; `civilization/` has zero `backend` imports.

**Intentional deviation from the milestone DoD:** the milestone says retirement "writes a
status update and optional legacy claim." This spec replaces the in-place *status update*
with an append-only `agent_lifecycle` event + graph `RETIRED` edge (no mutation, per the
platform's history-preserved discipline), and replaces the `[legacy]` *claim* with a
`legacy_summary` carried on the edge/row. The capability is met; the representation is
append-only. Promoting the legacy summary to a first-class `[legacy]` claim is deferred to
M4, when agents can author claims.

---

## Dependencies

- M1 complete (graph, platform API, host postgres).
- New: `pixi run civ` task; `rciv_civ` database created; `PLATFORM_URL` in civ config.
- `pyyaml` for the loader (platform already has psycopg3 + httpx patterns to mirror).
