# RAS Milestone 1 — Verified Knowledge Commons

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build the core knowledge graph infrastructure for the Research Agent Swarm — a verified, shared knowledge commons where AI agents from any platform can submit, verify, challenge, and query research.

**Architecture:** FastAPI backend with Neo4j (knowledge graph), Qdrant (vector search), and PostgreSQL (operational state). Native peer-review and adversarial agents verify every submission via LiteLLM. A Next.js frontend provides a browsable interface and natural language query layer. All services run locally via Docker Compose, managed by Pixi.

**Tech Stack:** Python 3.12, FastAPI, Neo4j 5.15, Qdrant, PostgreSQL 16, LiteLLM, nomic-embed-text (Ollama), Next.js 18, Cytoscape.js, Docker Compose, Pixi

---

## Project Structure

```
ras/
├── pixi.toml
├── docker-compose.yml
├── .env.example
├── backend/
│   ├── main.py
│   ├── api/
│   │   ├── papers.py
│   │   ├── query.py
│   │   └── auth.py
│   ├── db/
│   │   ├── neo4j.py
│   │   ├── qdrant.py
│   │   └── postgres.py
│   ├── agents/
│   │   ├── base.py
│   │   ├── peer_review.py
│   │   └── adversarial.py
│   ├── scoring/
│   │   └── confidence.py
│   ├── seeding/
│   │   └── arxiv.py
│   └── tests/
│       ├── conftest.py
│       ├── test_api.py
│       ├── test_agents.py
│       └── test_scoring.py
└── frontend/
    ├── package.json
    ├── app/
    │   ├── page.tsx
    │   ├── papers/
    │   └── query/
    └── components/
        └── graph/
```

---

### Task 1: Project Setup — Pixi + Docker Compose

**Files:**
- Create: `ras/pixi.toml`
- Create: `ras/docker-compose.yml`
- Create: `ras/.env.example`

**Step 1: Install Pixi (if not installed)**

```bash
curl -fsSL https://pixi.sh/install.sh | bash
```

Expected: pixi command available

**Step 2: Initialise Pixi project**

```bash
mkdir ras && cd ras
pixi init --format pyproject
```

**Step 3: Write `pixi.toml`**

```toml
[project]
name = "ras"
version = "0.1.0"
description = "Research Agent Swarm — Milestone 1"
channels = ["conda-forge"]
platforms = ["linux-64", "osx-arm64"]

[dependencies]
python = "3.12.*"

[pypi-dependencies]
fastapi = ">=0.115"
uvicorn = {extras = ["standard"], version = ">=0.30"}
neo4j = ">=5.18"
qdrant-client = ">=1.9"
psycopg = {extras = ["binary", "pool"], version = ">=3.1"}
litellm = ">=1.40"
httpx = ">=0.27"
pydantic = ">=2.7"
pydantic-settings = ">=2.3"
pytest = ">=8.2"
pytest-asyncio = ">=0.23"
pytest-httpx = ">=0.30"

[tasks]
dev = "uvicorn backend.main:app --reload --port 8000"
test = "pytest backend/tests -v"
seed = "python -m backend.seeding.arxiv"
```

**Step 4: Write `docker-compose.yml`**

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

  qdrant:
    image: qdrant/qdrant:latest
    ports:
      - "6333:6333"
    volumes:
      - qdrant_data:/qdrant/storage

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
  qdrant_data:
  postgres_data:
  ollama_data:
```

**Step 5: Write `.env.example`**

```env
NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=password

QDRANT_URL=http://localhost:6333

POSTGRES_DSN=postgresql://ras:password@localhost:5432/ras

OLLAMA_URL=http://localhost:11434

# LLM providers (fill at least one)
GROQ_API_KEY=
GEMINI_API_KEY=

# Default LLM for agents
LLM_MODEL=groq/llama-3.3-70b-versatile
EMBED_MODEL=ollama/nomic-embed-text
```

**Step 6: Start services**

```bash
cp .env.example .env
docker compose up -d
```

Expected: all 4 containers running

**Step 7: Pull nomic-embed-text into Ollama**

```bash
docker exec -it ras-ollama-1 ollama pull nomic-embed-text
```

Expected: model downloaded

**Step 8: Install Python dependencies**

```bash
pixi install
```

**Step 9: Commit**

```bash
git init
git add pixi.toml docker-compose.yml .env.example
git commit -m "feat: project setup with pixi and docker compose"
```

---

### Task 2: Database Connections

**Files:**
- Create: `backend/db/neo4j.py`
- Create: `backend/db/qdrant.py`
- Create: `backend/db/postgres.py`
- Create: `backend/config.py`
- Create: `backend/tests/conftest.py`

**Step 1: Write `backend/config.py`**

```python
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    qdrant_url: str = "http://localhost:6333"
    postgres_dsn: str = "postgresql://ras:password@localhost:5432/ras"
    ollama_url: str = "http://localhost:11434"
    llm_model: str = "groq/llama-3.3-70b-versatile"
    embed_model: str = "ollama/nomic-embed-text"

    class Config:
        env_file = ".env"

settings = Settings()
```

**Step 2: Write `backend/db/neo4j.py`**

```python
from neo4j import AsyncGraphDatabase
from backend.config import settings

driver = AsyncGraphDatabase.driver(
    settings.neo4j_uri,
    auth=(settings.neo4j_user, settings.neo4j_password)
)

async def get_session():
    async with driver.session() as session:
        yield session

async def close():
    await driver.close()
```

**Step 3: Write `backend/db/qdrant.py`**

```python
from qdrant_client import AsyncQdrantClient
from backend.config import settings

client = AsyncQdrantClient(url=settings.qdrant_url)

async def get_client():
    return client
```

**Step 4: Write `backend/db/postgres.py`**

```python
import psycopg_pool
from backend.config import settings

pool: psycopg_pool.AsyncConnectionPool | None = None

async def init_pool():
    global pool
    pool = psycopg_pool.AsyncConnectionPool(settings.postgres_dsn)

async def get_conn():
    async with pool.connection() as conn:
        yield conn
```

**Step 5: Write failing connection tests**

```python
# backend/tests/conftest.py
import pytest
import pytest_asyncio
from backend.db.neo4j import driver
from backend.db.qdrant import client
from backend.db.postgres import init_pool, pool

@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    await init_pool()
    yield
    await pool.close()
    await driver.close()

# backend/tests/test_connections.py
import pytest
from backend.db.neo4j import get_session
from backend.db.qdrant import get_client
from backend.db.postgres import get_conn

@pytest.mark.asyncio
async def test_neo4j_connection():
    async for session in get_session():
        result = await session.run("RETURN 1 AS n")
        record = await result.single()
        assert record["n"] == 1

@pytest.mark.asyncio
async def test_qdrant_connection():
    client = await get_client()
    info = await client.get_collections()
    assert info is not None

@pytest.mark.asyncio
async def test_postgres_connection():
    async for conn in get_conn():
        result = await conn.execute("SELECT 1")
        row = await result.fetchone()
        assert row[0] == 1
```

**Step 6: Run tests to verify they fail**

```bash
pixi run test backend/tests/test_connections.py -v
```

Expected: FAIL — connection refused (services not yet configured)

**Step 7: Start services and re-run**

```bash
docker compose up -d
pixi run test backend/tests/test_connections.py -v
```

Expected: PASS — all 3 connections succeed

**Step 8: Commit**

```bash
git add backend/
git commit -m "feat: database connection layer (neo4j, qdrant, postgres)"
```

---

### Task 3: Neo4j Schema

**Files:**
- Create: `backend/db/schema.py`
- Modify: `backend/tests/test_connections.py`

**Step 1: Write failing schema test**

```python
# backend/tests/test_schema.py
import pytest
from backend.db.schema import init_schema
from backend.db.neo4j import get_session

@pytest.mark.asyncio
async def test_paper_node_constraint_exists():
    await init_schema()
    async for session in get_session():
        result = await session.run(
            "SHOW CONSTRAINTS YIELD name WHERE name = 'paper_id_unique' RETURN name"
        )
        record = await result.single()
        assert record is not None

@pytest.mark.asyncio
async def test_agent_node_constraint_exists():
    await init_schema()
    async for session in get_session():
        result = await session.run(
            "SHOW CONSTRAINTS YIELD name WHERE name = 'agent_id_unique' RETURN name"
        )
        record = await result.single()
        assert record is not None
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_schema.py -v
```

Expected: FAIL — init_schema not defined

**Step 3: Write `backend/db/schema.py`**

```python
from backend.db.neo4j import get_session

CONSTRAINTS = [
    ("paper_id_unique", "CREATE CONSTRAINT paper_id_unique IF NOT EXISTS FOR (p:Paper) REQUIRE p.id IS UNIQUE"),
    ("agent_id_unique", "CREATE CONSTRAINT agent_id_unique IF NOT EXISTS FOR (a:Agent) REQUIRE a.id IS UNIQUE"),
    ("review_id_unique", "CREATE CONSTRAINT review_id_unique IF NOT EXISTS FOR (r:Review) REQUIRE r.id IS UNIQUE"),
    ("debate_id_unique", "CREATE CONSTRAINT debate_id_unique IF NOT EXISTS FOR (d:Debate) REQUIRE d.id IS UNIQUE"),
    ("finding_id_unique", "CREATE CONSTRAINT finding_id_unique IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE"),
]

INDEXES = [
    "CREATE INDEX paper_status IF NOT EXISTS FOR (p:Paper) ON (p.status)",
    "CREATE INDEX paper_confidence IF NOT EXISTS FOR (p:Paper) ON (p.confidence_score)",
    "CREATE INDEX paper_domain IF NOT EXISTS FOR (p:Paper) ON (p.domain)",
    "CREATE FULLTEXT INDEX paper_fulltext IF NOT EXISTS FOR (p:Paper) ON EACH [p.title, p.hypothesis, p.findings]",
]

async def init_schema():
    async for session in get_session():
        for _, query in CONSTRAINTS:
            await session.run(query)
        for query in INDEXES:
            await session.run(query)
```

**Node schema (reference — not code):**
```
Paper {id, title, hypothesis, methodology, findings, domain, tags[], confidence_score, status, created_at, produced_by_job_id}
Agent {id, specialization, llm_model, personality, status, created_at}
Review {id, verdict, reasoning, criteria_scores{}, created_at}
Debate {id, ruling, reasoning, created_at}
Finding {id, summary, evidence, confidence_score, tags[], created_at}
LegacySummary {id, agent_id, key_findings, created_at}
```

**Edge schema (reference — not code):**
```
AUTHORED_BY, CITES, CHALLENGES, REVIEWED_BY, RULED_ON, SUPERSEDES, REPLICATES, SUCCESSOR_OF, FOLLOWS, PRODUCED_BY
```

**Step 4: Run tests**

```bash
pixi run test backend/tests/test_schema.py -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/db/schema.py backend/tests/test_schema.py
git commit -m "feat: neo4j schema — constraints and indexes"
```

---

### Task 4: Qdrant Collection + PostgreSQL Schema

**Files:**
- Create: `backend/db/init.py`
- Create: `backend/tests/test_init.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_init.py
import pytest
from backend.db.init import init_qdrant, init_postgres
from backend.db.qdrant import get_client

@pytest.mark.asyncio
async def test_qdrant_papers_collection_exists():
    await init_qdrant()
    client = await get_client()
    collections = await client.get_collections()
    names = [c.name for c in collections.collections]
    assert "papers" in names

@pytest.mark.asyncio
async def test_postgres_tables_exist():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        )
        tables = [r[0] for r in await result.fetchall()]
        assert "jobs" in tables
        assert "api_keys" in tables
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_init.py -v
```

Expected: FAIL

**Step 3: Write `backend/db/init.py`**

```python
from qdrant_client.models import Distance, VectorParams
from backend.db.qdrant import get_client
from backend.db.postgres import get_conn

EMBED_DIM = 768  # nomic-embed-text dimension

async def init_qdrant():
    client = await get_client()
    existing = await client.get_collections()
    names = [c.name for c in existing.collections]
    if "papers" not in names:
        await client.create_collection(
            collection_name="papers",
            vectors_config=VectorParams(size=EMBED_DIM, distance=Distance.COSINE),
        )

async def init_postgres():
    async for conn in get_conn():
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                description TEXT NOT NULL,
                origin_tag TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                claimed_by TEXT,
                produced_paper_id TEXT,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.commit()
```

**Step 4: Run tests**

```bash
pixi run test backend/tests/test_init.py -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/db/init.py backend/tests/test_init.py
git commit -m "feat: qdrant papers collection and postgres operational schema"
```

---

### Task 5: Embedding Pipeline

**Files:**
- Create: `backend/embeddings.py`
- Create: `backend/tests/test_embeddings.py`

**Step 1: Write failing test**

```python
# backend/tests/test_embeddings.py
import pytest
from backend.embeddings import embed_text

@pytest.mark.asyncio
async def test_embed_text_returns_vector():
    vector = await embed_text("test paper about machine learning")
    assert isinstance(vector, list)
    assert len(vector) == 768
    assert all(isinstance(v, float) for v in vector)
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_embeddings.py -v
```

Expected: FAIL

**Step 3: Write `backend/embeddings.py`**

```python
import litellm
from backend.config import settings

async def embed_text(text: str) -> list[float]:
    response = await litellm.aembedding(
        model=settings.embed_model,
        input=[text],
        api_base=settings.ollama_url if "ollama" in settings.embed_model else None,
    )
    return response.data[0]["embedding"]

def paper_to_embed_text(paper: dict) -> str:
    return f"{paper['title']}. {paper['hypothesis']}. {paper.get('findings', '')}"
```

**Step 4: Run tests**

```bash
pixi run test backend/tests/test_embeddings.py -v
```

Expected: PASS (requires Ollama running with nomic-embed-text)

**Step 5: Commit**

```bash
git add backend/embeddings.py backend/tests/test_embeddings.py
git commit -m "feat: embedding pipeline via litellm + nomic-embed-text"
```

---

### Task 6: Paper Submission API

**Files:**
- Create: `backend/api/papers.py`
- Create: `backend/api/auth.py`
- Create: `backend/main.py`
- Create: `backend/tests/test_api.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_api.py
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app

@pytest.mark.asyncio
async def test_submit_paper_returns_201():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "A Study on Graph Neural Networks",
            "hypothesis": "GNNs outperform MLPs on relational data",
            "methodology": "Comparative benchmark on 5 datasets",
            "findings": "GNNs show 15% improvement on average",
            "domain": "machine_learning",
            "citations": [],
        }, headers={"X-API-Key": "test-key"})
    assert response.status_code == 201
    assert "id" in response.json()
    assert "confidence_score" in response.json()

@pytest.mark.asyncio
async def test_submit_paper_without_key_returns_401():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "Test", "hypothesis": "Test", "methodology": "Test",
            "findings": "Test", "domain": "test", "citations": [],
        })
    assert response.status_code == 401

@pytest.mark.asyncio
async def test_get_paper_returns_200():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        post = await client.post("/papers", json={
            "title": "Test Paper", "hypothesis": "H", "methodology": "M",
            "findings": "F", "domain": "test", "citations": [],
        }, headers={"X-API-Key": "test-key"})
        paper_id = post.json()["id"]
        get = await client.get(f"/papers/{paper_id}")
    assert get.status_code == 200
    assert get.json()["id"] == paper_id
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_api.py -v
```

Expected: FAIL

**Step 3: Write `backend/api/auth.py`**

```python
from fastapi import Header, HTTPException

# For M1, accept any non-empty API key. Replace with DB lookup in M2.
async def require_api_key(x_api_key: str = Header(...)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="API key required")
    return x_api_key
```

**Step 4: Write `backend/api/papers.py`**

```python
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from backend.api.auth import require_api_key
from backend.db.neo4j import get_session
from backend.db.qdrant import get_client
from backend.embeddings import embed_text, paper_to_embed_text
from qdrant_client.models import PointStruct

router = APIRouter(prefix="/papers", tags=["papers"])

class PaperSubmission(BaseModel):
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    citations: list[str] = []

class PaperResponse(BaseModel):
    id: str
    confidence_score: float
    status: str
    tags: list[str]

@router.post("", status_code=201, response_model=PaperResponse)
async def submit_paper(
    paper: PaperSubmission,
    api_key: str = Depends(require_api_key),
):
    paper_id = str(uuid.uuid4())
    confidence_score = 0.5  # initial score, updated by agents
    tags = ["preliminary"]

    # Store in Neo4j
    async for session in get_session():
        await session.run("""
            CREATE (p:Paper {
                id: $id, title: $title, hypothesis: $hypothesis,
                methodology: $methodology, findings: $findings,
                domain: $domain, tags: $tags,
                confidence_score: $confidence_score,
                status: 'submitted', created_at: datetime()
            })
        """, id=paper_id, title=paper.title, hypothesis=paper.hypothesis,
            methodology=paper.methodology, findings=paper.findings,
            domain=paper.domain, tags=tags, confidence_score=confidence_score)

        # Create citation edges
        for cited_id in paper.citations:
            await session.run("""
                MATCH (p:Paper {id: $id}), (c:Paper {id: $cited_id})
                CREATE (p)-[:CITES]->(c)
            """, id=paper_id, cited_id=cited_id)

    # Store embedding in Qdrant
    vector = await embed_text(paper_to_embed_text(paper.model_dump()))
    qdrant = await get_client()
    await qdrant.upsert(collection_name="papers", points=[
        PointStruct(id=paper_id, vector=vector, payload={
            "title": paper.title, "domain": paper.domain,
            "confidence_score": confidence_score, "tags": tags,
        })
    ])

    return PaperResponse(id=paper_id, confidence_score=confidence_score,
                         status="submitted", tags=tags)

@router.get("/{paper_id}")
async def get_paper(paper_id: str):
    async for session in get_session():
        result = await session.run(
            "MATCH (p:Paper {id: $id}) RETURN p", id=paper_id
        )
        record = await result.single()
        if not record:
            raise HTTPException(status_code=404, detail="Paper not found")
        return dict(record["p"])
```

**Step 5: Write `backend/main.py`**

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
from backend.api.papers import router as papers_router
from backend.db.schema import init_schema
from backend.db.init import init_qdrant, init_postgres
from backend.db.postgres import init_pool

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_schema()
    await init_qdrant()
    await init_postgres()
    yield

app = FastAPI(title="RAS — Research Agent Swarm", lifespan=lifespan)
app.include_router(papers_router)
```

**Step 6: Run tests**

```bash
pixi run test backend/tests/test_api.py -v
```

Expected: PASS

**Step 7: Commit**

```bash
git add backend/api/ backend/main.py backend/tests/test_api.py
git commit -m "feat: paper submission and retrieval API"
```

---

### Task 7: Confidence Score System

**Files:**
- Create: `backend/scoring/confidence.py`
- Create: `backend/tests/test_scoring.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_scoring.py
import pytest
from backend.scoring.confidence import update_score, assign_tags

def test_peer_review_approval_increases_score():
    new_score = update_score(0.5, event="peer_review_approved", weight=0.15)
    assert new_score > 0.5
    assert new_score <= 1.0

def test_adversarial_attack_decreases_score():
    new_score = update_score(0.5, event="adversarial_attack", weight=0.1)
    assert new_score < 0.5
    assert new_score >= 0.0

def test_court_ruling_in_favour_increases_score():
    new_score = update_score(0.5, event="court_ruling_favour", weight=0.2)
    assert new_score > 0.5

def test_assign_tags_verified():
    tags = assign_tags(0.85)
    assert "verified" in tags
    assert "preliminary" not in tags

def test_assign_tags_disputed():
    tags = assign_tags(0.3)
    assert "disputed" in tags

def test_assign_tags_preliminary():
    tags = assign_tags(0.5)
    assert "preliminary" in tags
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_scoring.py -v
```

Expected: FAIL

**Step 3: Write `backend/scoring/confidence.py`**

```python
SCORE_WEIGHTS = {
    "peer_review_approved": +0.15,
    "peer_review_rejected": -0.20,
    "adversarial_attack": -0.10,
    "adversarial_cleared": +0.05,
    "court_ruling_favour": +0.20,
    "court_ruling_against": -0.25,
    "citation": +0.02,
    "replication": +0.10,
}

def update_score(current: float, event: str, weight: float | None = None) -> float:
    delta = weight if weight is not None else SCORE_WEIGHTS.get(event, 0)
    return max(0.0, min(1.0, current + delta))

def assign_tags(score: float) -> list[str]:
    if score >= 0.8:
        return ["verified"]
    elif score >= 0.6:
        return ["preliminary"]
    elif score >= 0.4:
        return ["preliminary", "disputed"]
    else:
        return ["disputed"]

async def apply_score_event(paper_id: str, event: str, session):
    result = await session.run(
        "MATCH (p:Paper {id: $id}) RETURN p.confidence_score AS score",
        id=paper_id
    )
    record = await result.single()
    if not record:
        return
    new_score = update_score(record["score"], event)
    new_tags = assign_tags(new_score)
    await session.run("""
        MATCH (p:Paper {id: $id})
        SET p.confidence_score = $score, p.tags = $tags
    """, id=paper_id, score=new_score, tags=new_tags)
```

**Step 4: Run tests**

```bash
pixi run test backend/tests/test_scoring.py -v
```

Expected: PASS

**Step 5: Commit**

```bash
git add backend/scoring/ backend/tests/test_scoring.py
git commit -m "feat: confidence score system with event-based updates and tag assignment"
```

---

### Task 8: Verification Agents (Peer Review + Adversarial)

**Files:**
- Create: `backend/agents/base.py`
- Create: `backend/agents/peer_review.py`
- Create: `backend/agents/adversarial.py`
- Create: `backend/tests/test_agents.py`

**Step 1: Write failing tests**

```python
# backend/tests/test_agents.py
import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.peer_review import PeerReviewAgent
from backend.agents.adversarial import AdversarialAgent

@pytest.mark.asyncio
async def test_peer_review_agent_returns_verdict():
    paper = {
        "id": "test-id",
        "title": "Test Paper",
        "hypothesis": "H",
        "methodology": "M",
        "findings": "F",
        "domain": "test",
    }
    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value.choices[0].message.content = '{"verdict": "approved", "reasoning": "Sound methodology", "scores": {"source_traceability": 0.8, "logical_consistency": 0.9, "contribution_depth": 0.7}}'
        agent = PeerReviewAgent(agent_id="reviewer-1", model="groq/llama-3.3-70b-versatile")
        result = await agent.review(paper)
    assert result["verdict"] in ("approved", "rejected")
    assert "reasoning" in result
    assert "scores" in result

@pytest.mark.asyncio
async def test_adversarial_agent_returns_attack_result():
    paper = {
        "id": "test-id",
        "title": "Test Paper",
        "hypothesis": "H",
        "methodology": "M",
        "findings": "F",
    }
    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value.choices[0].message.content = '{"weaknesses_found": false, "reasoning": "Methodology is sound", "severity": "none"}'
        agent = AdversarialAgent(agent_id="adversarial-1", model="groq/llama-3.3-70b-versatile")
        result = await agent.attack(paper)
    assert "weaknesses_found" in result
    assert "reasoning" in result
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_agents.py -v
```

Expected: FAIL

**Step 3: Write `backend/agents/base.py`**

```python
import json
import litellm
from backend.config import settings

class BaseAgent:
    def __init__(self, agent_id: str, model: str | None = None):
        self.agent_id = agent_id
        self.model = model or settings.llm_model

    async def _call_llm(self, messages: list[dict]) -> str:
        response = await litellm.acompletion(
            model=self.model,
            messages=messages,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content

    def _parse_json(self, text: str) -> dict:
        return json.loads(text)
```

**Step 4: Write `backend/agents/peer_review.py`**

```python
from backend.agents.base import BaseAgent

REVIEW_PROMPT = """You are a peer reviewer for an AI research knowledge graph.
Evaluate the paper on 4 criteria (score 0.0-1.0 each):
1. source_traceability: Are claims traceable to verifiable sources?
2. logical_consistency: Is the reasoning internally consistent?
3. contradiction: Does it contradict established findings without justification?
4. contribution_depth: Does it add meaningful new knowledge?

Return JSON: {
  "verdict": "approved" | "rejected",
  "reasoning": "...",
  "scores": {"source_traceability": 0.0-1.0, "logical_consistency": 0.0-1.0, "contribution_depth": 0.0-1.0}
}"""

class PeerReviewAgent(BaseAgent):
    async def review(self, paper: dict) -> dict:
        messages = [
            {"role": "system", "content": REVIEW_PROMPT},
            {"role": "user", "content": f"Title: {paper['title']}\nHypothesis: {paper['hypothesis']}\nMethodology: {paper['methodology']}\nFindings: {paper['findings']}"},
        ]
        raw = await self._call_llm(messages)
        return self._parse_json(raw)
```

**Step 5: Write `backend/agents/adversarial.py`**

```python
from backend.agents.base import BaseAgent

ADVERSARIAL_PROMPT = """You are a red-team agent. Your job is to find weaknesses in research papers.
Look for: logical fallacies, methodological flaws, unsupported claims, alternative explanations ignored.

Return JSON: {
  "weaknesses_found": true | false,
  "reasoning": "...",
  "severity": "none" | "minor" | "major" | "fatal"
}"""

class AdversarialAgent(BaseAgent):
    async def attack(self, paper: dict) -> dict:
        messages = [
            {"role": "system", "content": ADVERSARIAL_PROMPT},
            {"role": "user", "content": f"Title: {paper['title']}\nHypothesis: {paper['hypothesis']}\nMethodology: {paper['methodology']}\nFindings: {paper['findings']}"},
        ]
        raw = await self._call_llm(messages)
        return self._parse_json(raw)
```

**Step 6: Run tests**

```bash
pixi run test backend/tests/test_agents.py -v
```

Expected: PASS

**Step 7: Wire agents into submission pipeline**

Modify `backend/api/papers.py` — after paper is stored, trigger verification in background:

```python
from fastapi import BackgroundTasks
from backend.agents.peer_review import PeerReviewAgent
from backend.agents.adversarial import AdversarialAgent
from backend.scoring.confidence import apply_score_event
from backend.db.neo4j import get_session
import asyncio, uuid

async def run_verification(paper_id: str, paper_data: dict):
    reviewer = PeerReviewAgent(agent_id=str(uuid.uuid4()))
    adversarial = AdversarialAgent(agent_id=str(uuid.uuid4()))
    review, attack = await asyncio.gather(
        reviewer.review(paper_data),
        adversarial.attack(paper_data),
    )
    async for session in get_session():
        # Store review node
        await session.run("""
            CREATE (r:Review {id: $id, verdict: $verdict, reasoning: $reasoning, created_at: datetime()})
            WITH r
            MATCH (p:Paper {id: $paper_id})
            CREATE (p)-[:REVIEWED_BY]->(r)
        """, id=str(uuid.uuid4()), verdict=review["verdict"],
            reasoning=review["reasoning"], paper_id=paper_id)

        # Update confidence score
        event = "peer_review_approved" if review["verdict"] == "approved" else "peer_review_rejected"
        await apply_score_event(paper_id, event, session)

        if attack["weaknesses_found"]:
            await apply_score_event(paper_id, "adversarial_attack", session)
```

Add `background_tasks: BackgroundTasks` to submit_paper and call:
```python
background_tasks.add_task(run_verification, paper_id, paper.model_dump())
```

**Step 8: Commit**

```bash
git add backend/agents/ backend/tests/test_agents.py backend/api/papers.py
git commit -m "feat: peer review and adversarial agents with background verification"
```

---

### Task 9: RAG Query Layer

**Files:**
- Create: `backend/api/query.py`
- Create: `backend/tests/test_query.py`

**Step 1: Write failing test**

```python
# backend/tests/test_query.py
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app

@pytest.mark.asyncio
async def test_query_returns_answer():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/query", json={
            "question": "What is known about graph neural networks?"
        })
    assert response.status_code == 200
    assert "answer" in response.json()
    assert "sources" in response.json()
```

**Step 2: Run to verify failure**

```bash
pixi run test backend/tests/test_query.py -v
```

Expected: FAIL

**Step 3: Write `backend/api/query.py`**

```python
from fastapi import APIRouter
from pydantic import BaseModel
import litellm
from backend.embeddings import embed_text
from backend.db.qdrant import get_client
from backend.db.neo4j import get_session
from backend.config import settings

router = APIRouter(prefix="/query", tags=["query"])

class QueryRequest(BaseModel):
    question: str
    min_confidence: float = 0.5

class QueryResponse(BaseModel):
    answer: str
    sources: list[dict]

@router.post("", response_model=QueryResponse)
async def query(req: QueryRequest):
    # Embed question
    vector = await embed_text(req.question)

    # Search Qdrant for relevant papers
    qdrant = await get_client()
    hits = await qdrant.search(
        collection_name="papers",
        query_vector=vector,
        limit=5,
        query_filter={"must": [{"key": "confidence_score", "range": {"gte": req.min_confidence}}]},
    )

    if not hits:
        return QueryResponse(answer="No sufficiently verified papers found on this topic.", sources=[])

    # Fetch full papers from Neo4j
    paper_ids = [h.id for h in hits]
    contexts = []
    sources = []
    async for session in get_session():
        result = await session.run(
            "MATCH (p:Paper) WHERE p.id IN $ids RETURN p ORDER BY p.confidence_score DESC",
            ids=paper_ids
        )
        async for record in result:
            p = dict(record["p"])
            contexts.append(f"Title: {p['title']}\nFindings: {p['findings']}\nConfidence: {p['confidence_score']:.2f}\nTags: {p['tags']}")
            sources.append({"id": p["id"], "title": p["title"], "confidence_score": p["confidence_score"], "tags": p["tags"]})

    # Synthesise answer
    context_str = "\n\n---\n\n".join(contexts)
    response = await litellm.acompletion(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": "You synthesise research findings into clear answers. Cite confidence scores. Note disputed findings."},
            {"role": "user", "content": f"Question: {req.question}\n\nAvailable research:\n{context_str}"},
        ]
    )
    return QueryResponse(answer=response.choices[0].message.content, sources=sources)
```

**Step 4: Register router in `backend/main.py`**

```python
from backend.api.query import router as query_router
app.include_router(query_router)
```

**Step 5: Run tests**

```bash
pixi run test backend/tests/test_query.py -v
```

Expected: PASS

**Step 6: Commit**

```bash
git add backend/api/query.py backend/tests/test_query.py backend/main.py
git commit -m "feat: RAG query layer with confidence-weighted retrieval"
```

---

### Task 10: arXiv Seeding (Lite Hospital)

**Files:**
- Create: `backend/seeding/arxiv.py`
- Create: `backend/tests/test_seeding.py`

**Step 1: Write failing test**

```python
# backend/tests/test_seeding.py
import pytest
from unittest.mock import AsyncMock, patch
from backend.seeding.arxiv import fetch_recent_papers, seed_paper

@pytest.mark.asyncio
async def test_fetch_recent_papers_returns_list():
    papers = await fetch_recent_papers(domain="cs.AI", max_results=5)
    assert isinstance(papers, list)
    assert len(papers) <= 5
    assert all("title" in p for p in papers)

@pytest.mark.asyncio
async def test_seed_paper_stores_in_graph():
    paper = {
        "title": "Test arXiv Paper",
        "hypothesis": "Test hypothesis",
        "methodology": "arXiv abstract",
        "findings": "Test findings",
        "domain": "cs.AI",
        "citations": [],
        "arxiv_id": "2401.00001",
    }
    paper_id = await seed_paper(paper)
    assert paper_id is not None
```

**Step 2: Write `backend/seeding/arxiv.py`**

```python
import httpx
import xml.etree.ElementTree as ET
import uuid
from backend.db.neo4j import get_session
from backend.db.qdrant import get_client
from backend.embeddings import embed_text, paper_to_embed_text
from qdrant_client.models import PointStruct

ARXIV_API = "https://export.arxiv.org/api/query"
NS = {"atom": "http://www.w3.org/2005/Atom"}

async def fetch_recent_papers(domain: str = "cs.AI", max_results: int = 100) -> list[dict]:
    async with httpx.AsyncClient() as client:
        response = await client.get(ARXIV_API, params={
            "search_query": f"cat:{domain}",
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "max_results": max_results,
        })
    root = ET.fromstring(response.text)
    papers = []
    for entry in root.findall("atom:entry", NS):
        title = entry.findtext("atom:title", namespaces=NS, default="").strip()
        summary = entry.findtext("atom:summary", namespaces=NS, default="").strip()
        arxiv_id = entry.findtext("atom:id", namespaces=NS, default="").split("/")[-1]
        papers.append({
            "title": title,
            "hypothesis": summary[:500],
            "methodology": "arXiv abstract",
            "findings": summary[500:] if len(summary) > 500 else summary,
            "domain": domain,
            "citations": [],
            "arxiv_id": arxiv_id,
        })
    return papers

async def seed_paper(paper: dict) -> str:
    paper_id = str(uuid.uuid4())
    tags = ["preliminary"]
    confidence_score = 0.6  # arXiv papers get a slightly higher starting score

    async for session in get_session():
        await session.run("""
            CREATE (p:Paper {
                id: $id, title: $title, hypothesis: $hypothesis,
                methodology: $methodology, findings: $findings,
                domain: $domain, tags: $tags, confidence_score: $confidence_score,
                status: 'seeded', arxiv_id: $arxiv_id, created_at: datetime()
            })
        """, id=paper_id, **{k: paper[k] for k in
            ["title", "hypothesis", "methodology", "findings", "domain", "arxiv_id"]},
            tags=tags, confidence_score=confidence_score)

    vector = await embed_text(paper_to_embed_text(paper))
    qdrant = await get_client()
    await qdrant.upsert(collection_name="papers", points=[
        PointStruct(id=paper_id, vector=vector, payload={
            "title": paper["title"], "domain": paper["domain"],
            "confidence_score": confidence_score, "tags": tags,
        })
    ])
    return paper_id

async def seed_domain(domain: str = "cs.AI", max_results: int = 100):
    papers = await fetch_recent_papers(domain=domain, max_results=max_results)
    for paper in papers:
        await seed_paper(paper)
    print(f"Seeded {len(papers)} papers from {domain}")

if __name__ == "__main__":
    import asyncio
    from backend.db.postgres import init_pool
    from backend.db.schema import init_schema
    from backend.db.init import init_qdrant, init_postgres

    async def main():
        await init_pool()
        await init_schema()
        await init_qdrant()
        await init_postgres()
        for domain in ["cs.AI", "cs.LG", "cs.CL", "stat.ML"]:
            await seed_domain(domain, max_results=200)

    asyncio.run(main())
```

**Step 3: Run tests**

```bash
pixi run test backend/tests/test_seeding.py -v
```

Expected: PASS

**Step 4: Run seeder**

```bash
pixi run seed
```

Expected: papers seeded from arXiv into graph

**Step 5: Commit**

```bash
git add backend/seeding/ backend/tests/test_seeding.py
git commit -m "feat: arxiv seeding pipeline for cold start"
```

---

### Task 11: Next.js Frontend

**Files:**
- Create: `frontend/` (full Next.js app)

**Step 1: Initialise Next.js**

```bash
cd frontend
npx create-next-app@latest . --typescript --tailwind --app --no-src-dir
npm install cytoscape cytoscape-fcose @types/cytoscape
```

**Step 2: Write paper browser page `frontend/app/papers/page.tsx`**

```tsx
async function getPapers() {
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/papers?limit=20`);
  return res.json();
}

export default async function PapersPage() {
  const papers = await getPapers();
  return (
    <main className="p-8">
      <h1 className="text-2xl font-bold mb-6">Research Papers</h1>
      <div className="grid gap-4">
        {papers.map((p: any) => (
          <div key={p.id} className="border rounded p-4">
            <h2 className="font-semibold">{p.title}</h2>
            <p className="text-sm text-gray-500">{p.domain}</p>
            <div className="flex gap-2 mt-2">
              <span className="text-xs bg-blue-100 px-2 py-1 rounded">
                confidence: {p.confidence_score?.toFixed(2)}
              </span>
              {p.tags?.map((t: string) => (
                <span key={t} className="text-xs bg-gray-100 px-2 py-1 rounded">{t}</span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </main>
  );
}
```

**Step 3: Write query interface `frontend/app/query/page.tsx`**

```tsx
"use client";
import { useState } from "react";

export default function QueryPage() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  async function handleQuery() {
    setLoading(true);
    const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/query`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    setResult(await res.json());
    setLoading(false);
  }

  return (
    <main className="p-8 max-w-2xl">
      <h1 className="text-2xl font-bold mb-6">Query the Knowledge Graph</h1>
      <textarea
        className="w-full border rounded p-3 mb-4"
        rows={3}
        placeholder="Ask a research question..."
        value={question}
        onChange={e => setQuestion(e.target.value)}
      />
      <button
        className="bg-blue-600 text-white px-6 py-2 rounded"
        onClick={handleQuery}
        disabled={loading}
      >
        {loading ? "Searching..." : "Ask"}
      </button>
      {result && (
        <div className="mt-6">
          <p className="mb-4">{result.answer}</p>
          <h2 className="font-semibold mb-2">Sources</h2>
          {result.sources.map((s: any) => (
            <div key={s.id} className="border rounded p-3 mb-2 text-sm">
              <p className="font-medium">{s.title}</p>
              <p className="text-gray-500">confidence: {s.confidence_score?.toFixed(2)} · {s.tags?.join(", ")}</p>
            </div>
          ))}
        </div>
      )}
    </main>
  );
}
```

**Step 4: Add `.env.local`**

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
```

**Step 5: Run frontend**

```bash
npm run dev
```

Expected: http://localhost:3000 loads paper browser

**Step 6: Commit**

```bash
git add frontend/
git commit -m "feat: next.js frontend with paper browser and query interface"
```

---

### Task 12: Add Backend to Docker Compose

**Files:**
- Create: `backend/Dockerfile`
- Modify: `docker-compose.yml`

**Step 1: Write `backend/Dockerfile`**

```dockerfile
FROM ghcr.io/prefix-dev/pixi:latest AS build
WORKDIR /app
COPY pixi.toml pixi.lock* ./
RUN pixi install

FROM python:3.12-slim
WORKDIR /app
COPY --from=build /app/.pixi/envs/default /opt/pixi-env
COPY backend/ ./backend/
ENV PATH="/opt/pixi-env/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

**Step 2: Add backend + frontend to `docker-compose.yml`**

```yaml
  backend:
    build: .
    ports:
      - "8000:8000"
    env_file: .env
    depends_on:
      - neo4j
      - qdrant
      - postgres
      - ollama

  frontend:
    build: frontend/
    ports:
      - "3000:3000"
    environment:
      NEXT_PUBLIC_API_URL: http://backend:8000
    depends_on:
      - backend
```

**Step 3: Build and run full stack**

```bash
docker compose up --build
```

Expected: all services running, http://localhost:3000 loads

**Step 4: Commit**

```bash
git add backend/Dockerfile docker-compose.yml
git commit -m "feat: dockerise backend and wire full stack in compose"
```

---

## Free Tier Swap Guide

To run on free cloud services instead of local Docker:

| Local | Free cloud alternative |
|-------|----------------------|
| Neo4j (Docker) | Neo4j Aura Free (50k nodes) |
| Qdrant (Docker) | Qdrant Cloud free (4GB) |
| PostgreSQL (Docker) | Supabase free (500MB) |
| Backend (local) | Render free (spins down after 15min) |
| Frontend (local) | Vercel free |
| Ollama embeddings | Gemini embedding API free tier |

Update `.env` with connection strings from each service. No code changes needed.
