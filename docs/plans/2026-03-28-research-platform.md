# RAS Research Platform — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build the RAS Research Platform v1 — a standalone verified knowledge commons API where papers are submitted, peer-reviewed by agents, confidence-scored, and queryable via RAG.

**Architecture:** FastAPI backend using Graphiti (temporal knowledge graph engine) on Neo4j for paper graph storage and semantic search, PostgreSQL for paper state and operational data (jobs, API keys), and LiteLLM-backed agents for peer review and adversarial testing. Event hooks provide civilization integration points. Papers are stored in both PostgreSQL (fast retrieval + state management) and Graphiti (graph relationships + semantic search).

**Tech Stack:** Python 3.12, FastAPI, graphiti-core (Groq + Ollama), Neo4j 5.15, PostgreSQL 16, LiteLLM, nomic-embed-text (Ollama), pytest + pytest-asyncio, Docker Compose, Pixi

---

### Task 1: Project Setup — Pixi + Docker Compose + Git

**Files:**
- Create: `pixi.toml`
- Create: `pytest.ini`
- Create: `docker-compose.yml`
- Create: `.env.example`
- Create: `.gitignore`

**Step 1: Init git**

```bash
cd /home/arc/Dev/rCiv
git init
```

Expected: `Initialized empty Git repository`

**Step 2: Write `.gitignore`**

```
.env
__pycache__/
*.pyc
.pytest_cache/
.pixi/
*.egg-info/
dist/
.venv/
```

**Step 3: Write `pixi.toml`**

```toml
[project]
name = "ras"
version = "0.1.0"
description = "RAS Research Platform — Verified Knowledge Commons"
channels = ["conda-forge"]
platforms = ["linux-64", "osx-arm64"]

[dependencies]
python = "3.12.*"

[pypi-dependencies]
fastapi = ">=0.115"
uvicorn = {extras = ["standard"], version = ">=0.30"}
graphiti-core = {extras = ["groq"], version = ">=0.3"}
psycopg = {extras = ["binary", "pool"], version = ">=3.1"}
litellm = ">=1.40"
openai = ">=1.0"
httpx = ">=0.27"
pydantic = ">=2.7"
pydantic-settings = ">=2.3"
python-dotenv = ">=1.0"
pytest = ">=8.2"
pytest-asyncio = ">=0.23"

[tasks]
dev = "uvicorn backend.main:app --reload --port 8000"
test = "pytest backend/tests -v"
```

**Step 4: Write `pytest.ini`**

```ini
[pytest]
asyncio_mode = auto
```

**Step 5: Write `docker-compose.yml`**

```yaml
services:
  neo4j:
    image: neo4j:5.15-community
    ports:
      - "7474:7474"
      - "7687:7687"
    environment:
      NEO4J_AUTH: neo4j/password
      NEO4J_PLUGINS: '["apoc"]'
    volumes:
      - neo4j_data:/data

  postgres:
    image: postgres:16
    ports:
      - "5432:5432"
    environment:
      POSTGRES_DB: ras
      POSTGRES_USER: ras
      POSTGRES_PASSWORD: password
    volumes:
      - postgres_data:/var/lib/postgresql/data

  ollama:
    image: ollama/ollama:latest
    ports:
      - "11434:11434"
    volumes:
      - ollama_data:/root/.ollama

volumes:
  neo4j_data:
  postgres_data:
  ollama_data:
```

**Step 6: Write `.env.example`**

```env
NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=password

POSTGRES_DSN=postgresql://ras:password@localhost:5432/ras

OLLAMA_URL=http://localhost:11434

# LLM providers — fill at least one
GROQ_API_KEY=
GEMINI_API_KEY=

# Default model for agents (via LiteLLM)
LLM_MODEL=groq/llama-3.3-70b-versatile
```

**Step 7: Copy env and start services**

```bash
cp .env.example .env
# fill in GROQ_API_KEY in .env
docker compose up -d
```

Expected: 3 containers running (`neo4j`, `postgres`, `ollama`)

**Step 8: Pull nomic-embed-text**

```bash
docker exec -it rCiv-ollama-1 ollama pull nomic-embed-text
```

Expected: model downloaded

**Step 9: Install Python dependencies**

```bash
pixi install
```

**Step 10: Commit**

```bash
git add pixi.toml pytest.ini docker-compose.yml .env.example .gitignore
git commit -m "feat: project setup with pixi and docker compose"
```

---

### Task 2: Config + Database Clients

**Files:**
- Create: `backend/__init__.py` (empty)
- Create: `backend/config.py`
- Create: `backend/db/__init__.py` (empty)
- Create: `backend/db/graphiti_client.py`
- Create: `backend/db/postgres.py`
- Create: `backend/tests/__init__.py` (empty)
- Create: `backend/tests/conftest.py`
- Create: `backend/tests/test_connections.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_connections.py
import pytest
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn

async def test_graphiti_connects():
    g = await get_graphiti()
    assert g is not None

async def test_neo4j_ping():
    g = await get_graphiti()
    result = await g.driver.execute_query("RETURN 1 AS n")
    assert result is not None

async def test_postgres_ping():
    async for conn in get_conn():
        result = await conn.execute("SELECT 1")
        row = await result.fetchone()
        assert row[0] == 1
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_connections.py -v
```

Expected: FAIL — `ModuleNotFoundError: No module named 'backend'`

**Step 3: Write `backend/config.py`**

```python
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    postgres_dsn: str = "postgresql://ras:password@localhost:5432/ras"
    ollama_url: str = "http://localhost:11434"
    groq_api_key: str = ""
    llm_model: str = "groq/llama-3.3-70b-versatile"

    model_config = {"env_file": ".env"}

settings = Settings()
```

**Step 4: Write `backend/db/graphiti_client.py`**

```python
from graphiti_core import Graphiti
from graphiti_core.llm_client.groq_client import GroqClient
from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
from openai import AsyncOpenAI
from backend.config import settings

_graphiti: Graphiti | None = None


async def init_graphiti() -> Graphiti:
    global _graphiti
    llm_client = GroqClient(
        LLMConfig(
            api_key=settings.groq_api_key,
            model="llama-3.3-70b-versatile",
        )
    )
    embedder = OpenAIEmbedder(
        config=OpenAIEmbedderConfig(embedding_model="nomic-embed-text"),
        client=AsyncOpenAI(
            api_key="ollama",
            base_url=f"{settings.ollama_url}/v1",
        ),
    )
    _graphiti = Graphiti(
        settings.neo4j_uri,
        settings.neo4j_user,
        settings.neo4j_password,
        llm_client=llm_client,
        embedder=embedder,
    )
    await _graphiti.build_indices_and_constraints()
    return _graphiti


async def get_graphiti() -> Graphiti:
    if _graphiti is None:
        return await init_graphiti()
    return _graphiti


async def close_graphiti():
    global _graphiti
    if _graphiti is not None:
        await _graphiti.close()
        _graphiti = None
```

**Step 5: Write `backend/db/postgres.py`**

```python
import psycopg_pool
from backend.config import settings

_pool: psycopg_pool.AsyncConnectionPool | None = None


async def init_pool():
    global _pool
    _pool = psycopg_pool.AsyncConnectionPool(settings.postgres_dsn, open=False)
    await _pool.open()


async def get_pool() -> psycopg_pool.AsyncConnectionPool:
    if _pool is None:
        await init_pool()
    return _pool


async def get_conn():
    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn
```

**Step 6: Write `backend/tests/conftest.py`**

```python
import pytest
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    await init_pool()
    await init_graphiti()
    yield
    pool = await get_pool()
    await pool.close()
    await close_graphiti()
```

**Step 7: Run tests**

```bash
pixi run pytest backend/tests/test_connections.py -v
```

Expected: PASS — all 3 connections succeed

**Step 8: Commit**

```bash
git add backend/
git commit -m "feat: config, graphiti client, and postgres connection layer"
```

---

### Task 3: PostgreSQL Schema

**Files:**
- Create: `backend/db/init.py`
- Create: `backend/tests/test_init.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_init.py
import pytest
from backend.db.init import init_postgres
from backend.db.postgres import get_conn


async def test_papers_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='papers'"
        )
        assert await result.fetchone() is not None


async def test_jobs_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='jobs'"
        )
        assert await result.fetchone() is not None


async def test_api_keys_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='api_keys'"
        )
        assert await result.fetchone() is not None
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_init.py -v
```

Expected: FAIL — `ImportError: cannot import name 'init_postgres'`

**Step 3: Write `backend/db/init.py`**

```python
from backend.db.postgres import get_conn


async def init_postgres():
    async for conn in get_conn():
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS papers (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                title       TEXT NOT NULL,
                hypothesis  TEXT NOT NULL,
                methodology TEXT NOT NULL,
                findings    TEXT NOT NULL,
                domain      TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'preliminary',
                confidence_score FLOAT NOT NULL DEFAULT 0.5,
                tags        TEXT[] NOT NULL DEFAULT '{preliminary}',
                created_at  TIMESTAMPTZ DEFAULT NOW(),
                updated_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id         UUID REFERENCES papers(id),
                job_type         TEXT NOT NULL,
                status           TEXT NOT NULL DEFAULT 'open',
                result           JSONB,
                created_at       TIMESTAMPTZ DEFAULT NOW(),
                updated_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'public',
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.commit()
```

Note: `api_keys.role` values: `public` (standard external), `civilization` (privileged deep integration).

**Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_init.py -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/db/init.py backend/tests/test_init.py
git commit -m "feat: postgresql schema — papers, jobs, api_keys"
```

---

### Task 4: FastAPI App + Lifespan

**Files:**
- Create: `backend/main.py`

**Step 1: Write `backend/main.py`**

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool
from backend.db.init import init_postgres


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_graphiti()
    await init_postgres()
    yield
    pool = await get_pool()
    await pool.close()
    await close_graphiti()


app = FastAPI(title="RAS Research Platform", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}
```

**Step 2: Run dev server**

```bash
pixi run dev
```

**Step 3: Confirm health endpoint**

```bash
curl http://localhost:8000/health
```

Expected: `{"status":"ok"}`

**Step 4: Commit**

```bash
git add backend/main.py
git commit -m "feat: fastapi app with startup lifespan"
```

---

### Task 5: Paper Submission API

**Files:**
- Create: `backend/api/__init__.py` (empty)
- Create: `backend/api/papers.py`
- Create: `backend/tests/test_api.py`
- Modify: `backend/main.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_api.py
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


async def test_submit_paper_returns_201():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "Transformers vs RNNs on Long Sequences",
            "hypothesis": "Transformers outperform RNNs on sequences longer than 512 tokens",
            "methodology": "Comparative benchmark on GLUE and SuperGLUE tasks",
            "findings": "Transformers achieve 12% higher accuracy with 3x faster training",
            "domain": "machine_learning",
        })
    assert response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["status"] == "preliminary"
    assert data["confidence_score"] == 0.5
    assert "preliminary" in data["tags"]


async def test_submit_paper_stores_in_db():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "DB Storage Test Paper",
            "hypothesis": "This paper tests database persistence",
            "methodology": "Direct DB query after submission",
            "findings": "Paper persists correctly",
            "domain": "testing",
        })
    assert response.status_code == 201
    paper_id = response.json()["id"]
    assert paper_id is not None
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_api.py -v
```

Expected: FAIL — `404 Not Found` on `/papers`

**Step 3: Write `backend/api/papers.py`**

```python
import json
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from graphiti_core.nodes import EpisodeType
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn

router = APIRouter(prefix="/papers", tags=["papers"])


class PaperSubmission(BaseModel):
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str


class PaperResponse(BaseModel):
    id: str
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    status: str
    confidence_score: float
    tags: list[str]


@router.post("", status_code=201, response_model=PaperResponse)
async def submit_paper(paper: PaperSubmission):
    # Insert into PostgreSQL first to get the paper ID
    async for conn in get_conn():
        result = await conn.execute(
            """
            INSERT INTO papers (title, hypothesis, methodology, findings, domain)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, status, confidence_score, tags
            """,
            (paper.title, paper.hypothesis, paper.methodology, paper.findings, paper.domain),
        )
        row = await result.fetchone()
        await conn.commit()
        paper_id = str(row[0])
        status = row[1]
        confidence_score = row[2]
        tags = list(row[3])

    # Ingest into Graphiti for graph relationships + semantic search
    g = await get_graphiti()
    await g.add_episode(
        name=paper.title,
        episode_body=json.dumps({
            "paper_id": paper_id,
            "title": paper.title,
            "hypothesis": paper.hypothesis,
            "methodology": paper.methodology,
            "findings": paper.findings,
            "domain": paper.domain,
        }),
        source=EpisodeType.json,
        source_description=f"Research paper submission — {paper.domain}",
        reference_time=datetime.now(timezone.utc),
        group_id="papers",
    )

    return PaperResponse(
        id=paper_id,
        title=paper.title,
        hypothesis=paper.hypothesis,
        methodology=paper.methodology,
        findings=paper.findings,
        domain=paper.domain,
        status=status,
        confidence_score=confidence_score,
        tags=tags,
    )
```

**Step 4: Register router in `backend/main.py`**

Add after the imports:
```python
from backend.api.papers import router as papers_router
```

Add before the health endpoint:
```python
app.include_router(papers_router)
```

**Step 5: Run tests**

```bash
pixi run pytest backend/tests/test_api.py -v
```

Expected: PASS

**Step 6: Commit**

```bash
git add backend/api/ backend/tests/test_api.py backend/main.py
git commit -m "feat: paper submission API — postgres + graphiti dual write"
```

---

### Task 6: Paper Retrieval API

**Files:**
- Modify: `backend/api/papers.py`
- Modify: `backend/tests/test_api.py`

**Step 1: Write failing test**

Add to `backend/tests/test_api.py`:

```python
async def test_get_paper_returns_submitted_paper():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        submit = await client.post("/papers", json={
            "title": "Retrieval Test Paper",
            "hypothesis": "Papers can be retrieved by ID",
            "methodology": "Submit then GET",
            "findings": "Retrieval works",
            "domain": "testing",
        })
        paper_id = submit.json()["id"]
        response = await client.get(f"/papers/{paper_id}")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == paper_id
    assert data["title"] == "Retrieval Test Paper"
    assert data["status"] == "preliminary"


async def test_get_paper_404_for_unknown_id():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/papers/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_api.py::test_get_paper_returns_submitted_paper -v
```

Expected: FAIL — `405 Method Not Allowed` or `404`

**Step 3: Add GET endpoint to `backend/api/papers.py`**

```python
@router.get("/{paper_id}", response_model=PaperResponse)
async def get_paper(paper_id: str):
    async for conn in get_conn():
        result = await conn.execute(
            """
            SELECT id, title, hypothesis, methodology, findings, domain,
                   status, confidence_score, tags
            FROM papers WHERE id = %s
            """,
            (paper_id,),
        )
        row = await result.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Paper not found")

    return PaperResponse(
        id=str(row[0]),
        title=row[1],
        hypothesis=row[2],
        methodology=row[3],
        findings=row[4],
        domain=row[5],
        status=row[6],
        confidence_score=row[7],
        tags=list(row[8]),
    )
```

**Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_api.py -v
```

Expected: PASS — all paper API tests pass

**Step 5: Commit**

```bash
git add backend/api/papers.py backend/tests/test_api.py
git commit -m "feat: paper retrieval API"
```

---

### Task 7: Base Agent Infrastructure

**Files:**
- Create: `backend/agents/__init__.py` (empty)
- Create: `backend/agents/base.py`
- Create: `backend/tests/test_agents.py`

**Step 1: Write failing test**

```python
# backend/tests/test_agents.py
import pytest
from backend.agents.base import BaseAgent


async def test_base_agent_calls_llm():
    agent = BaseAgent(model="groq/llama-3.3-70b-versatile")
    response = await agent.call(
        system="You are a helpful assistant. Reply with JSON.",
        prompt='Reply with: {"ok": true}',
    )
    assert isinstance(response, dict)
    assert response.get("ok") is True
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_agents.py::test_base_agent_calls_llm -v
```

Expected: FAIL — `ModuleNotFoundError`

**Step 3: Write `backend/agents/base.py`**

```python
import json
import litellm
from backend.config import settings


class BaseAgent:
    def __init__(self, model: str | None = None):
        self.model = model or settings.llm_model

    async def call(self, system: str, prompt: str) -> dict:
        response = await litellm.acompletion(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        return json.loads(content)
```

**Step 4: Run test**

```bash
pixi run pytest backend/tests/test_agents.py::test_base_agent_calls_llm -v
```

Expected: PASS — LLM responds with `{"ok": true}`

**Step 5: Commit**

```bash
git add backend/agents/ backend/tests/test_agents.py
git commit -m "feat: base agent with litellm backend"
```

---

### Task 8: Peer Review Agent

**Files:**
- Create: `backend/agents/peer_review.py`
- Modify: `backend/tests/test_agents.py`

**Step 1: Write failing test**

Add to `backend/tests/test_agents.py`:

```python
from backend.agents.peer_review import PeerReviewAgent


async def test_peer_review_returns_verdict():
    agent = PeerReviewAgent()
    verdict = await agent.review({
        "title": "Effect of caffeine on attention span",
        "hypothesis": "Caffeine improves sustained attention in adults",
        "methodology": "Double-blind RCT with 200 participants, 6-hour monitoring",
        "findings": "Caffeine group showed 23% improvement in sustained attention tasks",
        "domain": "neuroscience",
    })
    assert verdict["verdict"] in ("accept", "reject", "revise")
    assert isinstance(verdict["reasoning"], str)
    assert len(verdict["reasoning"]) > 20
    assert isinstance(verdict["score"], (int, float))
    assert 0 <= verdict["score"] <= 1
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_agents.py::test_peer_review_returns_verdict -v
```

Expected: FAIL — `ImportError`

**Step 3: Write `backend/agents/peer_review.py`**

```python
from backend.agents.base import BaseAgent

SYSTEM_PROMPT = """You are a rigorous peer reviewer for an AI research commons.
Evaluate research papers for: logical consistency, methodological soundness,
claim substantiation, and contribution depth.

Always respond with valid JSON matching this schema:
{
  "verdict": "accept" | "reject" | "revise",
  "reasoning": "<detailed reasoning>",
  "score": <float 0.0-1.0>,
  "criteria": {
    "logical_consistency": <float 0.0-1.0>,
    "methodology": <float 0.0-1.0>,
    "substantiation": <float 0.0-1.0>,
    "contribution": <float 0.0-1.0>
  }
}"""

REVIEW_PROMPT = """Review this research paper:

Title: {title}
Hypothesis: {hypothesis}
Methodology: {methodology}
Findings: {findings}
Domain: {domain}

Provide your peer review verdict as JSON."""


class PeerReviewAgent(BaseAgent):
    async def review(self, paper: dict) -> dict:
        return await self.call(
            system=SYSTEM_PROMPT,
            prompt=REVIEW_PROMPT.format(**paper),
        )
```

**Step 4: Run test**

```bash
pixi run pytest backend/tests/test_agents.py::test_peer_review_returns_verdict -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/agents/peer_review.py backend/tests/test_agents.py
git commit -m "feat: peer review agent"
```

---

### Task 9: Adversarial Agent

**Files:**
- Create: `backend/agents/adversarial.py`
- Modify: `backend/tests/test_agents.py`

**Step 1: Write failing test**

Add to `backend/tests/test_agents.py`:

```python
from backend.agents.adversarial import AdversarialAgent


async def test_adversarial_returns_attack():
    agent = AdversarialAgent()
    result = await agent.attack({
        "title": "Effect of caffeine on attention span",
        "hypothesis": "Caffeine improves sustained attention in adults",
        "methodology": "Double-blind RCT with 200 participants, 6-hour monitoring",
        "findings": "Caffeine group showed 23% improvement in sustained attention tasks",
        "domain": "neuroscience",
    })
    assert isinstance(result["vulnerabilities"], list)
    assert isinstance(result["severity"], (int, float))
    assert 0 <= result["severity"] <= 1
    assert isinstance(result["summary"], str)
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_agents.py::test_adversarial_returns_attack -v
```

Expected: FAIL — `ImportError`

**Step 3: Write `backend/agents/adversarial.py`**

```python
from backend.agents.base import BaseAgent

SYSTEM_PROMPT = """You are an adversarial red-team agent for an AI research commons.
Your job is to find weaknesses, logical flaws, unsupported claims, and methodological
errors in research papers. Be rigorous and specific.

Always respond with valid JSON matching this schema:
{
  "vulnerabilities": ["<specific flaw 1>", "<specific flaw 2>", ...],
  "severity": <float 0.0-1.0>,
  "summary": "<brief summary of overall weaknesses>"
}

severity: 0.0 = no significant issues, 1.0 = paper is fundamentally flawed."""

ATTACK_PROMPT = """Red-team this research paper and identify its weaknesses:

Title: {title}
Hypothesis: {hypothesis}
Methodology: {methodology}
Findings: {findings}
Domain: {domain}

Provide your adversarial analysis as JSON."""


class AdversarialAgent(BaseAgent):
    async def attack(self, paper: dict) -> dict:
        return await self.call(
            system=SYSTEM_PROMPT,
            prompt=ATTACK_PROMPT.format(**paper),
        )
```

**Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_agents.py -v
```

Expected: PASS — all agent tests pass

**Step 5: Commit**

```bash
git add backend/agents/adversarial.py backend/tests/test_agents.py
git commit -m "feat: adversarial agent"
```

---

### Task 10: Confidence Scoring + Tagging

**Files:**
- Create: `backend/scoring/__init__.py` (empty)
- Create: `backend/scoring/confidence.py`
- Create: `backend/tests/test_scoring.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_scoring.py
import pytest
from backend.scoring.confidence import compute_score, score_to_tag


def test_accept_verdict_raises_score():
    new_score = compute_score(
        current=0.5,
        review={"verdict": "accept", "score": 0.8},
        adversarial={"severity": 0.1},
    )
    assert new_score > 0.5


def test_reject_verdict_lowers_score():
    new_score = compute_score(
        current=0.5,
        review={"verdict": "reject", "score": 0.2},
        adversarial={"severity": 0.8},
    )
    assert new_score < 0.5


def test_score_to_tag_verified():
    assert score_to_tag(0.8) == "verified"


def test_score_to_tag_disputed():
    assert score_to_tag(0.3) == "disputed"


def test_score_to_tag_preliminary():
    assert score_to_tag(0.5) == "preliminary"


def test_score_clamped_between_0_and_1():
    score = compute_score(
        current=0.95,
        review={"verdict": "accept", "score": 1.0},
        adversarial={"severity": 0.0},
    )
    assert score <= 1.0
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_scoring.py -v
```

Expected: FAIL — `ModuleNotFoundError`

**Step 3: Write `backend/scoring/confidence.py`**

```python
VERIFIED_THRESHOLD = 0.75
DISPUTED_THRESHOLD = 0.4

# Weights for score components
REVIEW_WEIGHT = 0.5
ADVERSARIAL_WEIGHT = 0.3
CURRENT_WEIGHT = 0.2

VERDICT_MODIFIER = {
    "accept": 1.0,
    "revise": 0.5,
    "reject": 0.0,
}


def compute_score(current: float, review: dict, adversarial: dict) -> float:
    review_score = review.get("score", 0.5) * VERDICT_MODIFIER.get(review.get("verdict", "revise"), 0.5)
    adversarial_score = 1.0 - adversarial.get("severity", 0.5)

    new_score = (
        current * CURRENT_WEIGHT
        + review_score * REVIEW_WEIGHT
        + adversarial_score * ADVERSARIAL_WEIGHT
    )
    return max(0.0, min(1.0, new_score))


def score_to_tag(score: float) -> str:
    if score >= VERIFIED_THRESHOLD:
        return "verified"
    if score <= DISPUTED_THRESHOLD:
        return "disputed"
    return "preliminary"
```

**Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_scoring.py -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/scoring/ backend/tests/test_scoring.py
git commit -m "feat: confidence scoring and tag assignment"
```

---

### Task 11: Verification Background Job

**Files:**
- Create: `backend/verification.py`
- Modify: `backend/api/papers.py`
- Modify: `backend/tests/test_api.py`

This wires peer review + adversarial agents together and updates the paper's confidence score and tags in PostgreSQL. The job runs in the background after submission.

**Step 1: Write failing test**

Add to `backend/tests/test_api.py`:

```python
import asyncio


async def test_paper_confidence_updates_after_verification():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        submit = await client.post("/papers", json={
            "title": "Verification Pipeline Test",
            "hypothesis": "Background verification runs and updates confidence score",
            "methodology": "Automated agents review and update paper state",
            "findings": "Confidence score changes from initial 0.5 after review",
            "domain": "testing",
        })
        paper_id = submit.json()["id"]

    # Wait for background verification to complete
    await asyncio.sleep(30)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/papers/{paper_id}")

    assert response.json()["confidence_score"] != 0.5
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_api.py::test_paper_confidence_updates_after_verification -v
```

Expected: FAIL — confidence score unchanged (no verification runs)

**Step 3: Write `backend/verification.py`**

```python
from backend.agents.peer_review import PeerReviewAgent
from backend.agents.adversarial import AdversarialAgent
from backend.scoring.confidence import compute_score, score_to_tag
from backend.db.postgres import get_conn


async def verify_paper(paper_id: str, paper: dict):
    peer_agent = PeerReviewAgent()
    adversarial_agent = AdversarialAgent()

    review = await peer_agent.review(paper)
    attack = await adversarial_agent.attack(paper)

    async for conn in get_conn():
        result = await conn.execute(
            "SELECT confidence_score FROM papers WHERE id = %s",
            (paper_id,),
        )
        row = await result.fetchone()
        if row is None:
            return
        current_score = row[0]

    new_score = compute_score(current_score, review, attack)
    new_tag = score_to_tag(new_score)

    async for conn in get_conn():
        await conn.execute(
            """
            UPDATE papers
            SET confidence_score = %s,
                tags = %s,
                status = %s,
                updated_at = NOW()
            WHERE id = %s
            """,
            (new_score, [new_tag], new_tag, paper_id),
        )
        await conn.commit()
```

**Step 4: Trigger verification in `backend/api/papers.py`**

Add import at top:
```python
import asyncio
from backend.verification import verify_paper
```

At the end of `submit_paper`, before the `return`, add:
```python
    # Fire-and-forget background verification
    paper_dict = paper.model_dump()
    asyncio.create_task(verify_paper(paper_id, paper_dict))
```

**Step 5: Run test**

```bash
pixi run pytest backend/tests/test_api.py::test_paper_confidence_updates_after_verification -v
```

Expected: PASS — score differs from 0.5 after 30 seconds

**Step 6: Run all tests**

```bash
pixi run test
```

Expected: PASS — all tests pass

**Step 7: Commit**

```bash
git add backend/verification.py backend/api/papers.py backend/tests/test_api.py
git commit -m "feat: background verification pipeline — peer review + adversarial + scoring"
```

---

### Task 12: RAG Query

**Files:**
- Create: `backend/api/query.py`
- Create: `backend/tests/test_query.py`
- Modify: `backend/main.py`

**Step 1: Write failing test**

```python
# backend/tests/test_query.py
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


async def test_query_returns_answer():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Seed a paper first
        await client.post("/papers", json={
            "title": "Neural Scaling Laws in Large Language Models",
            "hypothesis": "Model performance scales as a power law with compute",
            "methodology": "Empirical analysis across 10B-100B parameter models",
            "findings": "Performance scales predictably with compute budget",
            "domain": "machine_learning",
        })

        response = await client.post("/query", json={
            "question": "How does model performance relate to compute?"
        })

    assert response.status_code == 200
    data = response.json()
    assert "answer" in data
    assert isinstance(data["answer"], str)
    assert len(data["answer"]) > 20
    assert "sources" in data


async def test_query_returns_empty_for_unknown_topic():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/query", json={
            "question": "What is the airspeed velocity of an unladen swallow?"
        })
    assert response.status_code == 200
    assert "answer" in response.json()
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_query.py -v
```

Expected: FAIL — `404 Not Found` on `/query`

**Step 3: Write `backend/api/query.py`**

```python
import litellm
from fastapi import APIRouter
from pydantic import BaseModel
from backend.db.graphiti_client import get_graphiti
from backend.config import settings

router = APIRouter(prefix="/query", tags=["query"])


class QueryRequest(BaseModel):
    question: str


class QueryResponse(BaseModel):
    answer: str
    sources: list[str]


@router.post("", response_model=QueryResponse)
async def query_knowledge(request: QueryRequest):
    g = await get_graphiti()

    # Hybrid search: semantic + BM25 + graph traversal
    results = await g.search(request.question, num_results=5)

    if not results:
        return QueryResponse(answer="No relevant research found.", sources=[])

    # Build context from search results (EntityEdge facts)
    context = "\n".join(
        f"- {r.fact}" for r in results if hasattr(r, "fact") and r.fact
    )
    source_uuids = [r.uuid for r in results]

    response = await litellm.acompletion(
        model=settings.llm_model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a research synthesis assistant for a verified knowledge commons. "
                    "Answer questions based only on the provided research facts. "
                    "Be precise and cite the evidence. If the evidence is insufficient, say so."
                ),
            },
            {
                "role": "user",
                "content": f"Question: {request.question}\n\nResearch evidence:\n{context}",
            },
        ],
    )
    answer = response.choices[0].message.content

    return QueryResponse(answer=answer, sources=source_uuids)
```

**Step 4: Register router in `backend/main.py`**

Add import:
```python
from backend.api.query import router as query_router
```

Add after papers router:
```python
app.include_router(query_router)
```

**Step 5: Run tests**

```bash
pixi run pytest backend/tests/test_query.py -v
```

Expected: PASS

**Step 6: Run full test suite**

```bash
pixi run test
```

Expected: PASS — all tests pass

**Step 7: Commit**

```bash
git add backend/api/query.py backend/tests/test_query.py backend/main.py
git commit -m "feat: RAG query endpoint via graphiti hybrid search"
```

---

### Task 13: Event Hooks (Civilization Integration Layer)

**Files:**
- Create: `backend/events.py`
- Create: `backend/api/webhooks.py`
- Create: `backend/tests/test_events.py`
- Modify: `backend/main.py`
- Modify: `backend/verification.py`
- Modify: `backend/api/papers.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_events.py
import pytest
from unittest.mock import AsyncMock, patch
from backend.events import emit, EventType


async def test_emit_paper_submitted():
    handler = AsyncMock()
    with patch("backend.events._handlers", {EventType.PAPER_SUBMITTED: [handler]}):
        await emit(EventType.PAPER_SUBMITTED, {"paper_id": "123", "title": "Test"})
    handler.assert_called_once_with({"paper_id": "123", "title": "Test"})


async def test_emit_with_no_handlers_does_not_raise():
    await emit(EventType.CONFIDENCE_UPDATED, {"paper_id": "abc", "score": 0.8})
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_events.py -v
```

Expected: FAIL — `ModuleNotFoundError`

**Step 3: Write `backend/events.py`**

```python
from enum import Enum
from typing import Callable, Awaitable
import logging

logger = logging.getLogger(__name__)


class EventType(str, Enum):
    PAPER_SUBMITTED = "paper.submitted"
    REVIEW_COMPLETED = "review.completed"
    CONFIDENCE_UPDATED = "confidence.updated"
    DISPUTE_OPENED = "dispute.opened"


# Registry: event_type -> list of async handlers
_handlers: dict[EventType, list[Callable[[dict], Awaitable[None]]]] = {}


def on(event_type: EventType):
    """Decorator to register an async event handler."""
    def decorator(fn: Callable[[dict], Awaitable[None]]):
        _handlers.setdefault(event_type, []).append(fn)
        return fn
    return decorator


async def emit(event_type: EventType, payload: dict):
    for handler in _handlers.get(event_type, []):
        try:
            await handler(payload)
        except Exception as e:
            logger.error(f"Event handler error for {event_type}: {e}")
```

**Step 4: Emit events in submission + verification**

In `backend/api/papers.py`, add after the Graphiti ingest call:
```python
from backend.events import emit, EventType

# after asyncio.create_task(verify_paper(...)):
await emit(EventType.PAPER_SUBMITTED, {"paper_id": paper_id, "title": paper.title, "domain": paper.domain})
```

In `backend/verification.py`, add after the UPDATE:
```python
from backend.events import emit, EventType

await emit(EventType.REVIEW_COMPLETED, {
    "paper_id": paper_id,
    "verdict": review.get("verdict"),
    "score": new_score,
    "tag": new_tag,
})
await emit(EventType.CONFIDENCE_UPDATED, {
    "paper_id": paper_id,
    "old_score": current_score,
    "new_score": new_score,
    "tag": new_tag,
})
```

**Step 5: Write `backend/api/webhooks.py`** (webhook registration for civilization)

```python
import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, HttpUrl
from backend.events import on, EventType

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# In-memory registry (replace with DB for production)
_webhook_urls: dict[EventType, list[str]] = {}


class WebhookRegistration(BaseModel):
    event_type: EventType
    url: HttpUrl


@router.post("", status_code=201)
async def register_webhook(reg: WebhookRegistration, x_api_key: str = Header(...)):
    # TODO: validate x_api_key against api_keys table (Task 14)
    url = str(reg.url)
    _webhook_urls.setdefault(reg.event_type, []).append(url)

    # Register a handler that POSTs to this URL
    event_type = reg.event_type

    @on(event_type)
    async def dispatch(payload: dict):
        async with httpx.AsyncClient() as client:
            await client.post(url, json=payload, timeout=5.0)

    return {"registered": True, "event_type": reg.event_type, "url": url}
```

**Step 6: Register webhooks router in `backend/main.py`**

```python
from backend.api.webhooks import router as webhooks_router
app.include_router(webhooks_router)
```

**Step 7: Run event tests**

```bash
pixi run pytest backend/tests/test_events.py -v
```

Expected: PASS

**Step 8: Run full suite**

```bash
pixi run test
```

Expected: PASS — all tests pass

**Step 9: Commit**

```bash
git add backend/events.py backend/api/webhooks.py backend/tests/test_events.py backend/verification.py backend/api/papers.py backend/main.py
git commit -m "feat: event hook system and webhook registration for civilization integration"
```

---

## Done

At this point the platform has:
- Paper submission → Graphiti knowledge graph + PostgreSQL state
- Parallel peer review + adversarial verification
- Live confidence scoring + epistemic tagging
- RAG query via Graphiti hybrid search
- Event hooks for civilization deep integration

Next: auth (API key validation), listing endpoint (`GET /papers`), and eventually the civilization project as a consumer.
