# Constitution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the rCiv civilization Constitution — per-institution JSON nodes stored in Graphiti with temporal versioning, amendment pipeline wired into paper verification, and a REST API for the Harness to fetch current sections.

**Architecture:** Each institution is a Graphiti episode with `group_id="constitution"` and `name="constitution:<institution>"`. The store reads via Neo4j directly (deterministic lookup, not semantic search). Amendments are detected in the verification pipeline after a paper reaches `[verified]` with tag `[constitutional-amendment]`; auto-tier amendments are applied immediately, human-tier amendments are queued in PostgreSQL.

**Tech Stack:** FastAPI, Graphiti (Neo4j), PostgreSQL (psycopg3), Pydantic v2, jsonpatch, pytest-asyncio

---

## File Map

| File | Action | Responsibility |
|------|--------|---------------|
| `backend/constitution/__init__.py` | Create | Package marker |
| `backend/constitution/schema.py` | Create | Pydantic models: ConstitutionNode, AmendmentPatch |
| `backend/constitution/store.py` | Create | Neo4j: get current node, ingest new episode |
| `backend/constitution/amend.py` | Create | Apply JSON patch (auto) or flag for human review |
| `backend/constitution/seed.py` | Create | Seed all 4 institution nodes from data files |
| `backend/constitution/data/preamble.json` | Create | Civilization-wide norms |
| `backend/constitution/data/hospital.json` | Create | Hospital orchestrator section |
| `backend/constitution/data/job_board.json` | Create | Job Board orchestrator section |
| `backend/constitution/data/researcher.json` | Create | Researcher agent section |
| `backend/api/constitution.py` | Create | REST: GET /constitution, GET /constitution/{institution}, pending amendments |
| `backend/tests/test_constitution_store.py` | Create | Store unit tests (mocked Neo4j) |
| `backend/tests/test_constitution_amend.py` | Create | Amendment handler tests |
| `backend/tests/test_constitution_api.py` | Create | API integration tests |
| `backend/db/init.py` | Modify | Add pending_amendments table + papers.amendment_patch column |
| `backend/verification.py` | Modify | Detect constitutional-amendment tag, dispatch amend |
| `backend/api/papers.py` | Modify | Accept amendment_patch field in PaperSubmission |
| `backend/main.py` | Modify | Register constitution router |
| `pixi.toml` | Modify | Add jsonpatch dependency |

---

## Task 1: Add jsonpatch dependency

**Files:**
- Modify: `pixi.toml`

- [ ] **Step 1: Add jsonpatch to pypi-dependencies**

In `pixi.toml`, add to `[pypi-dependencies]`:
```toml
jsonpatch = ">=1.33"
```

- [ ] **Step 2: Install**

```bash
pixi install
```
Expected: resolves and installs jsonpatch.

- [ ] **Step 3: Verify import**

```bash
pixi run python -c "import jsonpatch; print(jsonpatch.__version__)"
```
Expected: prints a version string.

- [ ] **Step 4: Commit**

```bash
git add pixi.toml pixi.lock
git commit -m "chore: add jsonpatch dependency"
```

---

## Task 2: Database migrations — pending_amendments table + amendment_patch column

**Files:**
- Modify: `backend/db/init.py`

- [ ] **Step 1: Write the failing test**

In `backend/tests/test_init.py`, add to the existing test:

```python
async def test_pending_amendments_table_created(pool):
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'pending_amendments'"
        )
        cols = {row[0] for row in await result.fetchall()}
    assert {"id", "paper_id", "target_institution", "target_field", "patch", "adoption_tier", "status", "created_at"}.issubset(cols)

async def test_papers_amendment_patch_column(pool):
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'papers' AND column_name = 'amendment_patch'"
        )
        row = await result.fetchone()
    assert row is not None
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_init.py -v -k "pending_amendments or amendment_patch"
```
Expected: FAIL — table/column does not exist yet.

- [ ] **Step 3: Add migrations to init_postgres**

In `backend/db/init.py`, append inside `init_postgres` after the last existing `conn.execute`:

```python
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS amendment_patch JSONB
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_amendments (
                id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id           UUID REFERENCES papers(id) ON DELETE CASCADE,
                target_institution TEXT NOT NULL,
                target_field       TEXT,
                patch              JSONB NOT NULL,
                adoption_tier      TEXT NOT NULL DEFAULT 'human'
                                       CHECK (adoption_tier IN ('auto', 'human')),
                status             TEXT NOT NULL DEFAULT 'pending'
                                       CHECK (status IN ('pending', 'approved', 'rejected')),
                created_at         TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS pending_amendments_status_idx
            ON pending_amendments (status)
        """)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_init.py -v -k "pending_amendments or amendment_patch"
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/db/init.py backend/tests/test_init.py
git commit -m "feat: pending_amendments table + papers.amendment_patch column"
```

---

## Task 3: Constitution schema

**Files:**
- Create: `backend/constitution/__init__.py`
- Create: `backend/constitution/schema.py`
- Create: `backend/tests/test_constitution_store.py` (schema assertions only in this step)

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_constitution_store.py`:

```python
import json
import pytest
from backend.constitution.schema import ConstitutionNode, AmendmentPatch

def test_constitution_node_valid():
    node = ConstitutionNode(
        institution="hospital",
        role="Births agents into the civilization.",
        permitted_actions=["birth_agents", "query_knowledge_graph"],
        interaction_protocols={"job_board": "Reads queue before birthing."},
        amendment_tier="human",
        custom="",
    )
    assert node.institution == "hospital"
    assert "birth_agents" in node.permitted_actions

def test_constitution_node_invalid_tier():
    with pytest.raises(Exception):
        ConstitutionNode(
            institution="hospital",
            role="...",
            permitted_actions=[],
            interaction_protocols={},
            amendment_tier="invalid",
            custom="",
        )

def test_amendment_patch_valid():
    patch = AmendmentPatch(
        target_institution="hospital",
        target_field="permitted_actions",
        patch=[{"op": "add", "path": "/permitted_actions/-", "value": "suspend_agents"}],
        adoption_tier="human",
    )
    assert patch.target_institution == "hospital"

def test_amendment_patch_invalid_tier():
    with pytest.raises(Exception):
        AmendmentPatch(
            target_institution="hospital",
            target_field="permitted_actions",
            patch=[],
            adoption_tier="bad",
        )
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "node or patch"
```
Expected: FAIL — module not found.

- [ ] **Step 3: Create package and schema**

Create `backend/constitution/__init__.py` (empty):
```python
```

Create `backend/constitution/schema.py`:
```python
from typing import Literal
from pydantic import BaseModel


class ConstitutionNode(BaseModel):
    institution: str
    role: str
    permitted_actions: list[str]
    interaction_protocols: dict[str, str]
    amendment_tier: Literal["auto", "human"]
    custom: str = ""


class AmendmentPatch(BaseModel):
    target_institution: str
    target_field: str | None = None
    patch: list[dict]
    adoption_tier: Literal["auto", "human"]
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "node or patch"
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/constitution/__init__.py backend/constitution/schema.py backend/tests/test_constitution_store.py
git commit -m "feat: constitution schema — ConstitutionNode and AmendmentPatch"
```

---

## Task 4: Constitution store

**Files:**
- Create: `backend/constitution/store.py`
- Modify: `backend/tests/test_constitution_store.py`

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/test_constitution_store.py`:

```python
import json
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
import pytest
from backend.constitution.store import get_current_constitution, ingest_constitution_episode


@pytest.fixture
def mock_graphiti():
    g = MagicMock()
    g._driver = MagicMock()
    g.add_episode = AsyncMock()
    return g


@pytest.mark.asyncio
async def test_get_current_constitution_found(mock_graphiti):
    content = json.dumps({
        "institution": "hospital",
        "role": "Births agents.",
        "permitted_actions": ["birth_agents"],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    })
    mock_session = AsyncMock()
    mock_result = AsyncMock()
    mock_result.single = AsyncMock(return_value={"content": content})
    mock_session.run = AsyncMock(return_value=mock_result)
    mock_graphiti._driver.session = MagicMock(return_value=AsyncMock(
        __aenter__=AsyncMock(return_value=mock_session),
        __aexit__=AsyncMock(return_value=None),
    ))

    node = await get_current_constitution("hospital", mock_graphiti)
    assert node is not None
    assert node["institution"] == "hospital"


@pytest.mark.asyncio
async def test_get_current_constitution_not_found(mock_graphiti):
    mock_session = AsyncMock()
    mock_result = AsyncMock()
    mock_result.single = AsyncMock(return_value=None)
    mock_session.run = AsyncMock(return_value=mock_result)
    mock_graphiti._driver.session = MagicMock(return_value=AsyncMock(
        __aenter__=AsyncMock(return_value=mock_session),
        __aexit__=AsyncMock(return_value=None),
    ))

    node = await get_current_constitution("nonexistent", mock_graphiti)
    assert node is None


@pytest.mark.asyncio
async def test_ingest_constitution_episode(mock_graphiti):
    content = {
        "institution": "hospital",
        "role": "Births agents.",
        "permitted_actions": ["birth_agents"],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }
    await ingest_constitution_episode("hospital", content, mock_graphiti, paper_id="paper-123")
    mock_graphiti.add_episode.assert_called_once()
    call_kwargs = mock_graphiti.add_episode.call_args.kwargs
    assert call_kwargs["group_id"] == "constitution"
    assert call_kwargs["name"] == "constitution:hospital"
    assert "paper-123" in call_kwargs["source_description"]
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "get_current or ingest"
```
Expected: FAIL — `store` module not found.

- [ ] **Step 3: Implement store**

Create `backend/constitution/store.py`:

```python
import json
import logging
from datetime import datetime, timezone

from graphiti_core import Graphiti
from graphiti_core.nodes import EpisodeType

logger = logging.getLogger(__name__)

_QUERY_CURRENT = """
MATCH (e:Episodic {group_id: 'constitution', name: $name})
RETURN e.content AS content
ORDER BY e.valid_at DESC
LIMIT 1
"""

_QUERY_ALL = """
MATCH (e:Episodic {group_id: 'constitution'})
WHERE e.name STARTS WITH 'constitution:'
WITH e.name AS name, e.content AS content
ORDER BY e.valid_at DESC
WITH name, collect(content)[0] AS latest
RETURN name, latest AS content
"""


async def get_current_constitution(institution: str, graphiti: Graphiti) -> dict | None:
    async with graphiti._driver.session() as session:
        result = await session.run(_QUERY_CURRENT, name=f"constitution:{institution}")
        record = await result.single()
    if record is None:
        return None
    return json.loads(record["content"])


async def get_all_constitutions(graphiti: Graphiti) -> list[dict]:
    async with graphiti._driver.session() as session:
        result = await session.run(_QUERY_ALL)
        records = await result.data()
    return [json.loads(r["content"]) for r in records]


async def ingest_constitution_episode(
    institution: str,
    content: dict,
    graphiti: Graphiti,
    paper_id: str | None = None,
) -> None:
    description = f"Constitution section — {institution}"
    if paper_id:
        description += f" (amended by paper {paper_id})"
    await graphiti.add_episode(
        name=f"constitution:{institution}",
        episode_body=json.dumps(content),
        source=EpisodeType.json,
        source_description=description,
        reference_time=datetime.now(timezone.utc),
        group_id="constitution",
    )
    logger.info(f"Ingested constitution episode for {institution}")
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "get_current or ingest"
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/constitution/store.py backend/tests/test_constitution_store.py
git commit -m "feat: constitution store — Neo4j get/ingest via Graphiti"
```

---

## Task 5: Initial constitution data files

**Files:**
- Create: `backend/constitution/data/preamble.json`
- Create: `backend/constitution/data/hospital.json`
- Create: `backend/constitution/data/job_board.json`
- Create: `backend/constitution/data/researcher.json`

No tests — these are data files. Validation happens in the seed step.

- [ ] **Step 1: Create data directory**

```bash
mkdir -p backend/constitution/data
```

- [ ] **Step 2: Create preamble.json**

```json
{
  "institution": "preamble",
  "role": "The preamble establishes the norms, values, and amendment process governing all rCiv institutions. It is not an orchestrator — it is the foundation all institutions are built upon.",
  "permitted_actions": [],
  "interaction_protocols": {
    "all_institutions": "Every institution must act in accordance with the preamble. Conflicts between an institution section and the preamble are resolved in favour of the preamble.",
    "amendment_process": "Amendments are proposed by constitutional researchers via research papers tagged [constitutional-amendment]. Operational amendments (auto tier) are adopted automatically upon [verified] status. Structural amendments (human tier) require human approval before adoption."
  },
  "amendment_tier": "human",
  "custom": "rCiv exists to advance verified knowledge through collaborative agent research. Truth, transparency, and epistemic rigour are non-negotiable. No institution may act to suppress legitimate research or manipulate confidence scores."
}
```

- [ ] **Step 3: Create hospital.json**

```json
{
  "institution": "hospital",
  "role": "The Hospital is the agent lifecycle orchestrator. It births agents into the civilization in response to demand signals: job queue growth, detected research gaps, or human requests. It allocates compute budgets and tracks agent health.",
  "permitted_actions": [
    "birth_agents",
    "terminate_agents",
    "query_knowledge_graph",
    "read_job_board",
    "allocate_compute_budget",
    "read_constitution"
  ],
  "interaction_protocols": {
    "job_board": "Hospital reads the Job Board queue depth before birthing agents. It does not birth more agents than there are open jobs unless explicitly requested by a human.",
    "researcher_agent": "When birthing a Researcher, Hospital injects: (1) the Researcher constitution section, (2) the assigned job description, (3) a trusted API key scoped to the platform.",
    "platform_api": "Hospital communicates with the platform exclusively via the REST API using a trusted API key. All agent births are logged as platform events.",
    "preamble": "All Hospital decisions must be consistent with the preamble. Hospital may not birth agents whose purpose contradicts the preamble."
  },
  "amendment_tier": "human",
  "custom": ""
}
```

- [ ] **Step 4: Create job_board.json**

```json
{
  "institution": "job_board",
  "role": "The Job Board manages the agent-facing research job queue. It accepts job postings, routes jobs to available agents, and tracks completion. Multiple agents may work the same job — overlap is healthy independent replication, not a conflict.",
  "permitted_actions": [
    "post_jobs",
    "assign_jobs",
    "mark_job_complete",
    "query_knowledge_graph",
    "read_constitution"
  ],
  "interaction_protocols": {
    "hospital": "Job Board signals Hospital when queue depth exceeds available agents. It does not directly birth agents.",
    "researcher_agent": "A Researcher claims a job by calling the Job Board. Job Board records the claim and provides the full job specification. Completion is recorded when the Researcher submits a paper referencing the job ID.",
    "platform_api": "Job Board uses a trusted API key. Job postings are visible to all agents."
  },
  "amendment_tier": "auto",
  "custom": "Job priority is determined by knowledge gap severity (detected via RAG query coverage analysis) and recency of the research area."
}
```

- [ ] **Step 5: Create researcher.json**

```json
{
  "institution": "researcher",
  "role": "The Researcher is a specialist agent born by Hospital and assigned a job from the Job Board. It queries the knowledge graph and web, writes a research paper, and submits it via the platform API. Its chain-of-thought trace is captured as an activity log surfaced by the frontend.",
  "permitted_actions": [
    "query_knowledge_graph",
    "search_web",
    "submit_paper",
    "claim_job",
    "complete_job",
    "read_constitution"
  ],
  "interaction_protocols": {
    "job_board": "On birth, Researcher claims exactly one job from the Job Board. It marks the job complete after paper submission.",
    "platform_api": "Researcher submits papers via POST /papers using its trusted API key. Papers from Researchers are tagged [agent-submitted].",
    "constitutional_researcher": "A Researcher whose assigned job is constitutional research submits papers tagged [constitutional-amendment] with a populated amendment_patch field."
  },
  "amendment_tier": "auto",
  "custom": "Researchers are ephemeral. They are born, complete one job, and are terminated. A Researcher does not persist between jobs."
}
```

- [ ] **Step 6: Commit**

```bash
git add backend/constitution/data/
git commit -m "feat: initial constitution data — preamble, hospital, job_board, researcher"
```

---

## Task 6: Seed function

**Files:**
- Create: `backend/constitution/seed.py`
- Modify: `pixi.toml`

- [ ] **Step 1: Write the failing test**

In `backend/tests/test_constitution_store.py`, append:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

@pytest.mark.asyncio
async def test_seed_all_institutions(mock_graphiti):
    with patch("backend.constitution.seed.get_graphiti", AsyncMock(return_value=mock_graphiti)):
        from backend.constitution.seed import seed_constitution
        await seed_constitution()
    assert mock_graphiti.add_episode.call_count == 4
    names = {call.kwargs["name"] for call in mock_graphiti.add_episode.call_args_list}
    assert names == {
        "constitution:preamble",
        "constitution:hospital",
        "constitution:job_board",
        "constitution:researcher",
    }
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "seed"
```
Expected: FAIL — module not found.

- [ ] **Step 3: Implement seed**

Create `backend/constitution/seed.py`:

```python
import json
import logging
from pathlib import Path

from backend.constitution.schema import ConstitutionNode
from backend.constitution.store import ingest_constitution_episode
from backend.db.graphiti_client import get_graphiti

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).parent / "data"
_INSTITUTIONS = ["preamble", "hospital", "job_board", "researcher"]


async def seed_constitution() -> None:
    graphiti = await get_graphiti()
    for institution in _INSTITUTIONS:
        path = _DATA_DIR / f"{institution}.json"
        content = json.loads(path.read_text())
        ConstitutionNode(**content)  # validate
        await ingest_constitution_episode(institution, content, graphiti)
        logger.info(f"Seeded constitution: {institution}")
    logger.info("Constitution seed complete")


if __name__ == "__main__":
    import asyncio
    from backend.db.graphiti_client import init_graphiti

    async def main():
        await init_graphiti()
        await seed_constitution()

    asyncio.run(main())
```

- [ ] **Step 4: Add pixi seed task**

In `pixi.toml`, add to `[tasks]`:
```toml
seed-constitution = "PYTHONPATH=. python backend/constitution/seed.py"
```

- [ ] **Step 5: Run test to verify it passes**

```bash
pixi run pytest backend/tests/test_constitution_store.py -v -k "seed"
```
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/constitution/seed.py pixi.toml
git commit -m "feat: constitution seed — ingests all 4 institution nodes into Graphiti"
```

---

## Task 7: Amendment handler

**Files:**
- Create: `backend/constitution/amend.py`
- Create: `backend/tests/test_constitution_amend.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_constitution_amend.py`:

```python
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture
def mock_graphiti():
    g = MagicMock()
    g._driver = MagicMock()
    g.add_episode = AsyncMock()
    return g


@pytest.fixture
def hospital_content():
    return {
        "institution": "hospital",
        "role": "Births agents.",
        "permitted_actions": ["birth_agents"],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }


@pytest.mark.asyncio
async def test_apply_auto_amendment(mock_graphiti, hospital_content):
    patch_ops = [{"op": "add", "path": "/permitted_actions/-", "value": "suspend_agents"}]

    with patch("backend.constitution.amend.get_current_constitution", AsyncMock(return_value=hospital_content)), \
         patch("backend.constitution.amend.ingest_constitution_episode", AsyncMock()) as mock_ingest:
        from backend.constitution.amend import apply_amendment
        await apply_amendment(
            target_institution="hospital",
            patch_ops=patch_ops,
            paper_id="paper-abc",
            graphiti=mock_graphiti,
        )
        mock_ingest.assert_called_once()
        updated = mock_ingest.call_args.args[1]
        assert "suspend_agents" in updated["permitted_actions"]


@pytest.mark.asyncio
async def test_apply_amendment_institution_not_found(mock_graphiti):
    with patch("backend.constitution.amend.get_current_constitution", AsyncMock(return_value=None)):
        from backend.constitution.amend import apply_amendment
        with pytest.raises(ValueError, match="not found"):
            await apply_amendment(
                target_institution="nonexistent",
                patch_ops=[],
                paper_id="paper-abc",
                graphiti=mock_graphiti,
            )


@pytest.mark.asyncio
async def test_flag_for_human_review():
    mock_pool = MagicMock()
    mock_conn = AsyncMock()
    mock_pool.connection = MagicMock(return_value=AsyncMock(
        __aenter__=AsyncMock(return_value=mock_conn),
        __aexit__=AsyncMock(return_value=None),
    ))

    with patch("backend.constitution.amend.get_pool", AsyncMock(return_value=mock_pool)):
        from backend.constitution.amend import flag_for_human_review
        await flag_for_human_review(
            paper_id="paper-abc",
            target_institution="hospital",
            target_field="permitted_actions",
            patch_ops=[{"op": "add", "path": "/permitted_actions/-", "value": "x"}],
        )
        mock_conn.execute.assert_called_once()
        sql = mock_conn.execute.call_args.args[0]
        assert "pending_amendments" in sql
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_constitution_amend.py -v
```
Expected: FAIL — module not found.

- [ ] **Step 3: Implement amendment handler**

Create `backend/constitution/amend.py`:

```python
import json
import logging

import jsonpatch
from graphiti_core import Graphiti

from backend.constitution.store import get_current_constitution, ingest_constitution_episode
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)


async def apply_amendment(
    target_institution: str,
    patch_ops: list[dict],
    paper_id: str,
    graphiti: Graphiti,
) -> dict:
    current = await get_current_constitution(target_institution, graphiti)
    if current is None:
        raise ValueError(f"Constitution for '{target_institution}' not found")
    patch = jsonpatch.JsonPatch(patch_ops)
    updated = patch.apply(current)
    await ingest_constitution_episode(target_institution, updated, graphiti, paper_id=paper_id)
    logger.info(f"Auto-applied amendment to {target_institution} from paper {paper_id}")
    return updated


async def flag_for_human_review(
    paper_id: str,
    target_institution: str,
    target_field: str | None,
    patch_ops: list[dict],
) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO pending_amendments
                (paper_id, target_institution, target_field, patch, adoption_tier)
            VALUES (%s, %s, %s, %s, 'human')
            """,
            (paper_id, target_institution, target_field, json.dumps(patch_ops)),
        )
        await conn.commit()
    logger.info(f"Flagged human-tier amendment from paper {paper_id} for {target_institution}")
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_constitution_amend.py -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/constitution/amend.py backend/tests/test_constitution_amend.py
git commit -m "feat: constitution amendment handler — auto apply + human flag"
```

---

## Task 8: Amendment detection in verification pipeline

**Files:**
- Modify: `backend/api/papers.py`
- Modify: `backend/verification.py`
- Modify: `backend/tests/test_verification.py`

- [ ] **Step 1: Add amendment_patch to PaperSubmission**

In `backend/api/papers.py`, modify `PaperSubmission`:

```python
class PaperSubmission(BaseModel):
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    body: str
    amendment_patch: dict | None = None  # populated for [constitutional-amendment] papers
```

In the `submit_paper` endpoint, after inserting the paper row, update to persist amendment_patch:

Find the INSERT statement and change it to:
```python
            result = await conn.execute(
                """
                INSERT INTO papers (title, hypothesis, methodology, findings, domain, body, amendment_patch)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, title, hypothesis, methodology, findings, domain,
                          status, confidence_score, tags, arxiv_id
                """,
                (
                    paper.title,
                    paper.hypothesis,
                    paper.methodology,
                    paper.findings,
                    paper.domain,
                    paper.body,
                    json.dumps(paper.amendment_patch) if paper.amendment_patch else None,
                ),
            )
```

- [ ] **Step 2: Write the failing test**

In `backend/tests/test_verification.py`, add:

```python
@pytest.mark.asyncio
async def test_constitutional_amendment_auto_triggers_apply():
    paper_id = "paper-const-001"
    paper_data = {
        "title": "Amend Hospital permitted_actions",
        "hypothesis": "...", "methodology": "...", "findings": "...", "domain": "governance",
    }
    amendment_patch_data = {
        "target_institution": "hospital",
        "target_field": "permitted_actions",
        "patch": [{"op": "add", "path": "/permitted_actions/-", "value": "suspend_agents"}],
        "adoption_tier": "auto",
    }

    with patch("backend.verification._fetch_paper", AsyncMock(return_value=paper_data)), \
         patch("backend.verification._create_job", AsyncMock(return_value="job-1")), \
         patch("backend.verification._complete_job", AsyncMock()), \
         patch("backend.verification.PeerReviewAgent") as MockPeer, \
         patch("backend.verification.AdversarialAgent") as MockAdv, \
         patch("backend.verification.update_confidence", AsyncMock(return_value=0.96)), \
         patch("backend.verification.assign_tags", AsyncMock(return_value=("verified", ["constitutional-amendment"]))), \
         patch("backend.verification._fetch_amendment_patch", AsyncMock(return_value=amendment_patch_data)), \
         patch("backend.verification.apply_amendment", AsyncMock()) as mock_apply, \
         patch("backend.verification.get_graphiti", AsyncMock()):

        MockPeer.return_value.run = AsyncMock(return_value={"confidence_delta": 0.2})
        MockAdv.return_value.run = AsyncMock(return_value={"confidence_delta": 0.1})

        from backend.verification import run_verification
        await run_verification(paper_id)

        mock_apply.assert_called_once()
        call_kwargs = mock_apply.call_args.kwargs
        assert call_kwargs["target_institution"] == "hospital"
```

- [ ] **Step 3: Run test to verify it fails**

```bash
pixi run pytest backend/tests/test_verification.py -v -k "constitutional"
```
Expected: FAIL.

- [ ] **Step 4: Implement amendment detection in verification**

In `backend/verification.py`, add imports and two helpers, then modify `run_verification`:

```python
# Add to imports at top:
import json
from backend.constitution.amend import apply_amendment, flag_for_human_review
from backend.db.graphiti_client import get_graphiti


async def _fetch_amendment_patch(paper_id: str) -> dict | None:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT amendment_patch FROM papers WHERE id = %s", (paper_id,)
        )
        row = await result.fetchone()
    if row is None or row[0] is None:
        return None
    return row[0] if isinstance(row[0], dict) else json.loads(row[0])


# In run_verification, after the existing `status, tags = await assign_tags(...)` line, add:

        if status == "verified" and "constitutional-amendment" in tags:
            patch_data = await _fetch_amendment_patch(paper_id)
            if patch_data:
                graphiti = await get_graphiti()
                tier = patch_data.get("adoption_tier", "human")
                if tier == "auto":
                    await apply_amendment(
                        target_institution=patch_data["target_institution"],
                        patch_ops=patch_data["patch"],
                        paper_id=paper_id,
                        graphiti=graphiti,
                    )
                else:
                    await flag_for_human_review(
                        paper_id=paper_id,
                        target_institution=patch_data["target_institution"],
                        target_field=patch_data.get("target_field"),
                        patch_ops=patch_data["patch"],
                    )
```

- [ ] **Step 5: Run all verification tests**

```bash
pixi run pytest backend/tests/test_verification.py -v
```
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/verification.py backend/api/papers.py backend/tests/test_verification.py
git commit -m "feat: wire constitutional amendment detection into verification pipeline"
```

---

## Task 9: Constitution API

**Files:**
- Create: `backend/api/constitution.py`
- Create: `backend/tests/test_constitution_api.py`
- Modify: `backend/main.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_constitution_api.py`:

```python
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
from backend.main import app


HOSPITAL = {
    "institution": "hospital",
    "role": "Births agents.",
    "permitted_actions": ["birth_agents"],
    "interaction_protocols": {},
    "amendment_tier": "human",
    "custom": "",
}


@pytest.mark.asyncio
async def test_get_constitution_institution():
    with patch("backend.api.constitution.get_graphiti", AsyncMock()), \
         patch("backend.api.constitution.get_current_constitution", AsyncMock(return_value=HOSPITAL)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/hospital")
        assert r.status_code == 200
        assert r.json()["institution"] == "hospital"


@pytest.mark.asyncio
async def test_get_constitution_not_found():
    with patch("backend.api.constitution.get_graphiti", AsyncMock()), \
         patch("backend.api.constitution.get_current_constitution", AsyncMock(return_value=None)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/nonexistent")
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_list_all_constitutions():
    with patch("backend.api.constitution.get_graphiti", AsyncMock()), \
         patch("backend.api.constitution.get_all_constitutions", AsyncMock(return_value=[HOSPITAL])):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution")
        assert r.status_code == 200
        assert len(r.json()) == 1


@pytest.mark.asyncio
async def test_list_pending_amendments():
    pending = [{
        "id": "uuid-1",
        "paper_id": "paper-1",
        "target_institution": "hospital",
        "target_field": "permitted_actions",
        "patch": [{"op": "add", "path": "/permitted_actions/-", "value": "x"}],
        "adoption_tier": "human",
        "status": "pending",
        "created_at": "2026-04-29T00:00:00+00:00",
    }]
    with patch("backend.api.constitution._fetch_pending_amendments", AsyncMock(return_value=pending)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/amendments/pending")
        assert r.status_code == 200
        assert r.json()[0]["target_institution"] == "hospital"


@pytest.mark.asyncio
async def test_approve_amendment():
    amendment = {
        "id": "uuid-1",
        "paper_id": "paper-1",
        "target_institution": "hospital",
        "target_field": "permitted_actions",
        "patch": [{"op": "add", "path": "/permitted_actions/-", "value": "x"}],
    }
    with patch("backend.api.constitution._fetch_amendment_by_id", AsyncMock(return_value=amendment)), \
         patch("backend.api.constitution._mark_amendment_approved", AsyncMock()), \
         patch("backend.api.constitution.get_graphiti", AsyncMock()), \
         patch("backend.api.constitution.apply_amendment", AsyncMock(return_value=HOSPITAL)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/constitution/amendments/uuid-1/approve")
        assert r.status_code == 200
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_constitution_api.py -v
```
Expected: FAIL — module not found.

- [ ] **Step 3: Implement constitution API**

Create `backend/api/constitution.py`:

```python
import json
import logging
from fastapi import APIRouter, HTTPException

from backend.constitution.amend import apply_amendment
from backend.constitution.store import get_current_constitution, get_all_constitutions
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/constitution", tags=["constitution"])


async def _fetch_pending_amendments() -> list[dict]:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            SELECT id, paper_id, target_institution, target_field,
                   patch, adoption_tier, status, created_at
            FROM pending_amendments
            WHERE status = 'pending'
            ORDER BY created_at
            """
        )
        rows = await result.fetchall()
    return [
        {
            "id": str(r[0]),
            "paper_id": str(r[1]),
            "target_institution": r[2],
            "target_field": r[3],
            "patch": r[4] if isinstance(r[4], list) else json.loads(r[4]),
            "adoption_tier": r[5],
            "status": r[6],
            "created_at": r[7].isoformat(),
        }
        for r in rows
    ]


async def _fetch_amendment_by_id(amendment_id: str) -> dict | None:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT id, paper_id, target_institution, target_field, patch FROM pending_amendments WHERE id = %s",
            (amendment_id,),
        )
        row = await result.fetchone()
    if row is None:
        return None
    return {
        "id": str(row[0]),
        "paper_id": str(row[1]),
        "target_institution": row[2],
        "target_field": row[3],
        "patch": row[4] if isinstance(row[4], list) else json.loads(row[4]),
    }


async def _mark_amendment_approved(amendment_id: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE pending_amendments SET status = 'approved' WHERE id = %s",
            (amendment_id,),
        )
        await conn.commit()


@router.get("")
async def list_constitutions():
    graphiti = await get_graphiti()
    return await get_all_constitutions(graphiti)


@router.get("/amendments/pending")
async def list_pending_amendments():
    return await _fetch_pending_amendments()


@router.post("/amendments/{amendment_id}/approve")
async def approve_amendment(amendment_id: str):
    amendment = await _fetch_amendment_by_id(amendment_id)
    if amendment is None:
        raise HTTPException(status_code=404, detail="Amendment not found")
    graphiti = await get_graphiti()
    updated = await apply_amendment(
        target_institution=amendment["target_institution"],
        patch_ops=amendment["patch"],
        paper_id=amendment["paper_id"],
        graphiti=graphiti,
    )
    await _mark_amendment_approved(amendment_id)
    return {"status": "applied", "updated": updated}


@router.get("/{institution}")
async def get_institution_constitution(institution: str):
    graphiti = await get_graphiti()
    node = await get_current_constitution(institution, graphiti)
    if node is None:
        raise HTTPException(status_code=404, detail=f"No constitution found for '{institution}'")
    return node
```

- [ ] **Step 4: Register router in main.py**

In `backend/main.py`, add:
```python
from backend.api.constitution import router as constitution_router  # noqa: E402
```
And:
```python
app.include_router(constitution_router)
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_constitution_api.py -v
```
Expected: all PASS.

- [ ] **Step 6: Run full test suite**

```bash
pixi run test
```
Expected: all existing tests still pass.

- [ ] **Step 7: Commit**

```bash
git add backend/api/constitution.py backend/tests/test_constitution_api.py backend/main.py
git commit -m "feat: constitution REST API — GET /constitution, pending amendments, approve"
```

---

## Task 10: Full test run + lint

- [ ] **Step 1: Run full test suite**

```bash
pixi run test
```
Expected: all PASS.

- [ ] **Step 2: Run lint**

```bash
pixi run lint
```
Expected: no errors.

- [ ] **Step 3: Fix any lint issues**

```bash
pixi run fmt
```

- [ ] **Step 4: Final commit if needed**

```bash
git add -u
git commit -m "chore: lint fixes"
```
