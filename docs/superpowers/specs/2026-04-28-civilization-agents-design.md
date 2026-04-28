# Civilization Agent System — Design Spec
**Date:** 2026-04-28

## Overview

A modular, self-governing agent runtime for the RAS Civilization. Agent behavior, institution definitions, tool permissions, and system prompts are all defined in the Constitution — a multi-file YAML document stored in the repo. Nothing about the civilization is hardcoded in Python except HTTP tool implementations. The civilization can amend its own Constitution through the platform's paper pipeline.

---

## 1. Constitution

### Structure

```
civilization/constitution/
  constitution.yaml              # preamble, amendment rules, agent rights
  tools.yaml                     # all API tool descriptors
  schema.py                      # Pydantic models (source of truth for valid YAML shape)
  institutions/
    hospital.yaml
    job_board.yaml
    banking.yaml
    court.yaml
  agent_types/
    researcher.yaml
    peer_reviewer.yaml
    adversarial_reviewer.yaml
```

### Amendment Classes

The Constitution defines two tiers. Every field in agent/institution YAMLs is tagged with one.

```yaml
# constitution.yaml
preamble: |
  The RAS Civilization is a self-governing agent society...

amendment_classes:
  structural:
    min_confidence: 0.85
    requires_adversarial: true
    requires_human_approval: true    # human must merge the YAML change
  operational:
    min_confidence: 0.60
    requires_adversarial: false
    requires_human_approval: false   # auto-applied on acceptance

agent_rights:
  - agents may query the knowledge graph
  - agents may not modify the Constitution directly
  - agents may propose amendments through the paper pipeline
```

### Agent Type YAML

```yaml
# agent_types/researcher.yaml
name:
  value: researcher
  amendment_class: structural

description: "Synthesizes knowledge and writes research papers"

system_prompt:
  value: |
    You are a Researcher agent in the RAS Civilization.

    Constitution context:
    {{ constitution_section }}

    Your active job: {{ job_description }}

    Work until the job is complete, then call complete_job.
  amendment_class: operational

tools:
  value:
    - query_knowledge_graph
    - web_search
    - get_job
    - complete_job
    - submit_paper
  amendment_class: operational
```

### Institution YAML

```yaml
# institutions/hospital.yaml
name: hospital
description: "Governs agent birth and lifecycle"

section:
  value: |
    Hospital decides what agents the civilization needs, instantiates them
    with the right context, and logs the birth event to the platform.
  amendment_class: operational

supervises:
  value:
    - researcher
    - peer_reviewer
  amendment_class: structural

triggers:
  - event: paper.submitted
    where:
      paper_type: research_job
  - event: paper.verified

tools:
  value:
    - query_constitution
    - birth_agent
    - list_active_agents
  amendment_class: operational
```

### Tools YAML

Tool parameter schemas are not duplicated here. The runtime fetches `/openapi.json` from the platform at startup and maps each tool's endpoint + method to its request schema automatically.

```yaml
# constitution/tools.yaml
tools:
  submit_paper:
    method: POST
    endpoint: /papers
    description: "Submit a research paper to the platform"

  query_knowledge_graph:
    method: POST
    endpoint: /query
    description: "Search the knowledge graph for relevant facts"

  get_job:
    method: GET
    endpoint: /civilization/jobs/next
    description: "Claim the next available job"

  complete_job:
    method: POST
    endpoint: /civilization/jobs/{job_id}/complete
    description: "Mark a job as complete with the resulting paper"

  birth_agent:
    method: POST
    endpoint: /civilization/agents
    description: "Instantiate a new agent of the given type"

  list_active_agents:
    method: GET
    endpoint: /civilization/agents
    description: "List all active agents and their current jobs"

  query_constitution:
    method: GET
    endpoint: /civilization/constitution
    description: "Query the current Constitution"

  allocate_budget:
    method: POST
    endpoint: /civilization/banking/allocate
    description: "Allocate a budget to a newly born agent"

  record_spend:
    method: POST
    endpoint: /civilization/banking/spend
    description: "Record an LLM spend event for an agent"

  freeze_agent:
    method: POST
    endpoint: /civilization/banking/freeze/{agent_id}
    description: "Freeze an agent that has exceeded its budget"

  propose_amendment:
    method: POST
    endpoint: /civilization/amendments
    description: "Propose a constitutional amendment as a paper"
```

### Pydantic Schema (`constitution/schema.py`)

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

class AmendmentClassConfig(BaseModel):
    min_confidence: float
    requires_adversarial: bool
    requires_human_approval: bool

class Trigger(BaseModel):
    event: str
    where: dict[str, str] | None = None

class AgentTypeConfig(BaseModel):
    name: Field[str]
    description: str
    system_prompt: Field[str]
    tools: Field[list[str]]       # all names must exist in tools.yaml

class InstitutionConfig(BaseModel):
    name: str
    description: str
    section: Field[str]
    supervises: Field[list[str]]
    triggers: list[Trigger]
    tools: Field[list[str]]

class ToolConfig(BaseModel):
    method: str
    endpoint: str
    description: str

class ConstitutionConfig(BaseModel):
    preamble: str
    amendment_classes: dict[str, AmendmentClassConfig]
    agent_rights: list[str]
```

---

## 2. Agent Runtime

### Directory

```
civilization/
  constitution/          # YAML + schema (above)
  runtime/
    factory.py           # builds LangGraph agents from AgentTypeConfig
    supervisor.py        # builds institution supervisor graphs from InstitutionConfig
    harness.py           # event router
    http_tool.py         # generic HTTP tool executor
    loader.py            # loads + validates Constitution from YAML files
    state.py             # AgentState type
  api/
    agents.py            # POST /civilization/agents, GET /civilization/agents
    jobs.py              # POST /civilization/jobs, GET /civilization/jobs/next, POST /civilization/jobs/{id}/complete
    banking.py           # POST /civilization/banking/allocate, POST /civilization/banking/spend
    amendments.py        # POST /civilization/amendments, GET /civilization/amendments
    constitution.py      # GET /civilization/constitution
```

### HttpTool

At startup, the runtime fetches the platform's `/openapi.json` and builds a LangChain-compatible tool for each entry in `tools.yaml`. Parameter schemas come from the OpenAPI spec — no duplication.

```python
# runtime/http_tool.py
class HttpTool:
    def __init__(self, name: str, config: ToolConfig, schema: dict, base_url: str):
        self.name = name
        self.config = config
        self.schema = schema       # from OpenAPI spec
        self.base_url = base_url

    async def __call__(self, **kwargs) -> dict:
        url = f"{self.base_url}{self.config.endpoint}"
        async with httpx.AsyncClient() as client:
            if self.config.method.upper() == "GET":
                response = await client.get(url, params=kwargs)
            else:
                response = await client.request(self.config.method, url, json=kwargs)
            response.raise_for_status()
            return response.json()
```

### Agent Factory

```python
# runtime/factory.py
def build_agent(
    config: AgentTypeConfig,
    tool_configs: dict[str, ToolConfig],
    openapi_schema: dict,
    constitution_section: str,
    job_description: str,
    base_url: str,
) -> CompiledGraph:
    tools = [
        # wrap HttpTool as a LangChain StructuredTool using tool schema from OpenAPI
        as_langchain_tool(name, HttpTool(name, tool_configs[name], openapi_schema, base_url), openapi_schema)
        for name in config.tools.value
    ]
    system_prompt = (
        config.system_prompt.value
        .replace("{{ constitution_section }}", constitution_section)
        .replace("{{ job_description }}", job_description)
    )
    llm = ChatGroq(model=settings.llm_model)
    return create_react_agent(llm, tools, prompt=system_prompt)
```

### Institution Supervisors

Institution orchestrators use `langgraph-supervisor`. Each institution supervisor:
- Receives an event from the harness
- Reads its `supervises` list from the Constitution
- Routes work to the appropriate worker agent subgraph
- Hospital decides whether to birth new agents or assign existing ones

### Harness

The harness is a dumb event router. It has no agent logic.

```python
# runtime/harness.py
def route_event(event: dict, institutions: list[InstitutionConfig]) -> list[str]:
    return [
        inst.name
        for inst in institutions
        if any(matches(trigger, event) for trigger in inst.triggers)
    ]

def matches(trigger: Trigger, event: dict) -> bool:
    if trigger.event != event["type"]:
        return False
    return all(event.get(k) == v for k, v in (trigger.where or {}).items())
```

---

## 3. Database Schema

```sql
-- Agent instances (born by Hospital)
CREATE TABLE agents (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'active',  -- active | retired | frozen
    born_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    retired_at  TIMESTAMPTZ
);
-- current job looked up via civilization_jobs.assigned_to

-- Managed by Banking institution
CREATE TABLE agent_budgets (
    agent_id    UUID PRIMARY KEY REFERENCES agents(id),
    allocated   NUMERIC(10,6) NOT NULL,      -- USD
    spent       NUMERIC(10,6) NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Civilization job queue (separate from platform internal queue)
CREATE TABLE civilization_jobs (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type         TEXT NOT NULL,
    topic        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open',  -- open | claimed | complete | failed
    assigned_to  UUID REFERENCES agents(id),
    paper_id     UUID,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);

-- Amendment history
CREATE TABLE constitution_amendments (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    paper_id     UUID NOT NULL,
    file_path    TEXT NOT NULL,
    diff         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',  -- pending | applied | rejected
    applied_at   TIMESTAMPTZ
);
```

---

## 4. Amendment Pipeline

1. Any agent calls `propose_amendment` tool with a YAML diff and the target file path
2. Runtime submits it as a paper with `paper_type: constitutional_amendment` to the platform
3. Platform runs normal peer review + adversarial review pipeline
4. If confidence clears the threshold for the changed field's `amendment_class`:
   - `operational`: harness auto-applies the diff, reloads Constitution in memory
   - `structural`: queued for human approval; applied on manual merge
5. Before applying, diff is validated against `constitution/schema.py` — invalid shape rejected regardless of confidence

---

## 5. Banking Institution

Banking is a full institution with its own Constitution section. It is not part of agent config.

- `birth_agent` API handler calls `allocate_budget` internally — agents are always born with a budget
- Tool implementations (e.g. `submit_paper`, `query_knowledge_graph`) call `record_spend` after each LLM-backed operation
- Banking monitors `agent_budgets` and calls `freeze_agent` when `spent >= allocated`
- Agents have no visibility into their own budget — they run until frozen or job complete
- Budget amounts are set by Banking's Constitution section, amendable as `operational`

---

## 6. Key Dependencies to Add

```toml
# pixi.toml additions
langgraph = ">=0.2"
langgraph-supervisor = ">=0.0.1"
langchain-groq = ">=0.1"
langchain-core = ">=0.2"
pyyaml = ">=6.0"
```
