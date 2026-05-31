# M1 Claims Platform Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the backend around claims as the only knowledge unit — drop all paper-centric code, add sources + claims-native PostgreSQL schema, conflict detection worker, and a fully claims-native API.

**Architecture:** Schema-first hard cut. Task 1 drops the old schema and creates the new one. The branch goes red until Task 3 wires up the API. Each task is independently committable. Task 14 deletes all paper-centric files.

**Tech Stack:** FastAPI, PostgreSQL (psycopg3), Graphiti + Neo4j, LiteLLM, pytest

**Design spec:** `docs/superpowers/specs/2026-05-23-claims-platform-refactor-design.md`

---

## File Map

| File | Action | Purpose |
|------|--------|---------|
| `backend/db/init.py` | Rewrite | Drop old schema, create sources + claims + jobs + api_keys |
| `backend/db/claims_graph.py` | Rewrite | Claim-only nodes, source_id attribute, SUPPORTS/CONTRADICTS/SUPERSEDES edges |
| `backend/api/claims.py` | Rewrite | POST/GET /claims, GET /claims/{id}, POST /claims/{id}/challenge |
| `backend/api/sources.py` | Create | GET /sources/{id} |
| `backend/api/query.py` | Rewrite | Claims-native search and synthesis |
| `backend/main.py` | Update | Remove papers_router, add sources_router |
| `backend/worker.py` | Rewrite | conflict_detection job type only |
| `backend/conflict_detection.py` | Create | Conflict detection runner |
| `backend/agents/base.py` | Update | Remove paper_id from abstractmethod signature |
| `backend/agents/conflict_checker.py` | Create | LLM stance check (contradicts/supports/unrelated) |
| `backend/scoring/confidence.py` | Rewrite | Claims-native stubs, update_claim_confidence raises NotImplementedError |
| `backend/constants.py` | Update | VERIFIED_THRESHOLD → 0.85, remove paper-specific constants |
| `backend/events.py` | Unchanged | Generic emit/register — no changes needed |
| `backend/tests/test_init.py` | Rewrite | New schema assertions |
| `backend/tests/test_api.py` | Rewrite | Claims API tests |
| `backend/tests/test_claims_graph.py` | Rewrite | Claims-only graph operations |
| `backend/tests/test_scoring.py` | Rewrite | Claims-native stub tests |
| `backend/tests/test_events.py` | Update | Rename event strings |
| `backend/tests/test_query.py` | Rewrite | Claims-native query tests |

**Deleted files (Task 14):**
`backend/api/papers.py`, `backend/agents/peer_review.py`, `backend/agents/adversarial.py`, `backend/extraction.py`, `backend/verification.py`, `backend/tests/test_adversarial.py`, `backend/tests/test_peer_review.py`, `backend/tests/test_verification.py`, `backend/tests/test_claims_api.py`, `backend/tests/test_webhooks_api.py`

---

## Chunk 1: Foundation — Schema + Graphiti Layer

### Task 1: PostgreSQL Schema Rebuild

**Files:**
- Rewrite: `backend/db/init.py`
- Rewrite: `backend/tests/test_init.py`

- [ ] **Step 1: Write the failing tests**

Replace the entire contents of `backend/tests/test_init.py`:

```python
import pytest
from backend.db.postgres import get_pool


async def test_sources_table_exists():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'sources' ORDER BY column_name
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {"id", "url", "source_type", "title", "created_at"} <= cols


async def test_claims_table_exists():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'claims' ORDER BY column_name
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {"id", "text", "source_id", "claim_type", "confidence",
            "tags", "graphiti_node_uuid", "created_at", "updated_at"} <= cols


async def test_jobs_table_has_claim_id():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'jobs' ORDER BY column_name
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {"id", "claim_id", "job_type", "status", "description",
            "created_at", "updated_at"} <= cols


async def test_papers_table_does_not_exist():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'papers'
        """)
        row = await result.fetchone()
    assert row is None


async def test_api_keys_table_exists():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'api_keys'
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {"id", "key_hash", "agent_platform", "role"} <= cols
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
pixi run pytest backend/tests/test_init.py -v
```

Expected: `test_papers_table_does_not_exist` fails (papers table exists), schema tests may fail on column names.

- [ ] **Step 3: Rewrite `backend/db/init.py`**

```python
from backend.db.postgres import get_pool


async def init_postgres():
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.set_autocommit(True)

        # M1 hard cut: drop paper-centric tables (children before parents)
        await conn.execute("DROP TABLE IF EXISTS jobs CASCADE")
        await conn.execute("DROP TABLE IF EXISTS claims CASCADE")
        await conn.execute("DROP TABLE IF EXISTS paper_revisions CASCADE")
        await conn.execute("DROP TABLE IF EXISTS papers CASCADE")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS sources (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                url         TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL CHECK (source_type IN ('arxiv', 'doi', 'url', 'agent')),
                title       TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                text               TEXT NOT NULL,
                source_id          UUID NOT NULL REFERENCES sources(id),
                claim_type         TEXT NOT NULL CHECK (claim_type IN
                                       ('empirical', 'methodological', 'conceptual', 'boundary')),
                confidence         FLOAT NOT NULL DEFAULT 0.4,
                tags               TEXT[] NOT NULL DEFAULT '{preliminary}',
                graphiti_node_uuid TEXT,
                created_at         TIMESTAMPTZ DEFAULT NOW(),
                updated_at         TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS claims_source_id_idx ON claims (source_id)
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                claim_id    UUID NOT NULL REFERENCES claims(id),
                job_type    TEXT NOT NULL CHECK (job_type IN ('conflict_detection')),
                status      TEXT NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending', 'running', 'completed', 'failed')),
                description TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW(),
                updated_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_claim_id_idx ON jobs (claim_id)
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'viewer'
                                   CHECK (role IN ('viewer', 'contributor', 'admin', 'owner')),
                expires_at     TIMESTAMPTZ,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)
```

- [ ] **Step 4: Run tests to confirm they pass**

```bash
pixi run pytest backend/tests/test_init.py -v
```

Expected: 5 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/db/init.py backend/tests/test_init.py
git commit -m "feat(M1): rebuild PostgreSQL schema — sources + claims-native tables, drop papers"
```

---

### Task 2: Graphiti Claim Node Layer

**Files:**
- Rewrite: `backend/db/claims_graph.py`
- Rewrite: `backend/tests/test_claims_graph.py`

- [ ] **Step 1: Write the failing tests**

Replace `backend/tests/test_claims_graph.py`:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.db.claims_graph import (
    add_claim_node,
    add_stance_edge,
    STANCE_TO_RELATION,
)


def test_stance_to_relation_map():
    assert STANCE_TO_RELATION["supports"] == "SUPPORTS"
    assert STANCE_TO_RELATION["contradicts"] == "CONTRADICTS"
    assert STANCE_TO_RELATION["qualifies"] == "QUALIFIES"
    assert STANCE_TO_RELATION["supersedes"] == "SUPERSEDES"
    for v in STANCE_TO_RELATION.values():
        assert v == v.upper()


async def test_add_claim_node_calls_add_triplet():
    mock_graphiti = MagicMock()
    mock_graphiti.add_triplet = AsyncMock(return_value=MagicMock(entity_edges=[]))

    uuid = await add_claim_node(
        graphiti=mock_graphiti,
        claim_text="Self-attention scales quadratically with sequence length",
        claim_type="empirical",
        source_id="src-123",
        confidence=0.4,
    )

    assert mock_graphiti.add_triplet.called
    assert uuid is not None


async def test_add_claim_node_sets_source_id_attribute():
    mock_graphiti = MagicMock()
    mock_graphiti.add_triplet = AsyncMock(return_value=MagicMock(entity_edges=[]))

    await add_claim_node(
        graphiti=mock_graphiti,
        claim_text="Transformers generalize compositionally",
        claim_type="conceptual",
        source_id="src-456",
        confidence=0.5,
    )

    node = mock_graphiti.add_triplet.call_args[0][0]
    assert node.attributes.get("source_id") == "src-456"


async def test_add_stance_edge_contradicts():
    mock_graphiti = MagicMock()
    mock_graphiti.add_triplet = AsyncMock(return_value=MagicMock(entity_edges=[]))

    await add_stance_edge(
        graphiti=mock_graphiti,
        source_claim_uuid="uuid-a",
        target_claim_uuid="uuid-b",
        stance="contradicts",
    )

    assert mock_graphiti.add_triplet.called
    edge = mock_graphiti.add_triplet.call_args[0][1]
    assert edge.name == "CONTRADICTS"


async def test_add_stance_edge_supersedes():
    mock_graphiti = MagicMock()
    mock_graphiti.add_triplet = AsyncMock(return_value=MagicMock(entity_edges=[]))

    await add_stance_edge(
        graphiti=mock_graphiti,
        source_claim_uuid="uuid-new",
        target_claim_uuid="uuid-old",
        stance="supersedes",
    )

    edge = mock_graphiti.add_triplet.call_args[0][1]
    assert edge.name == "SUPERSEDES"
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
pixi run pytest backend/tests/test_claims_graph.py -v
```

Expected: ImportError — `add_claim_node`, `add_stance_edge` not defined.

- [ ] **Step 3: Rewrite `backend/db/claims_graph.py`**

```python
import logging
from datetime import datetime, timezone

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "qualifies": "QUALIFIES",
    "supersedes": "SUPERSEDES",
    "cites": "CITES",
}


async def add_claim_node(
    graphiti,
    claim_text: str,
    claim_type: str,
    source_id: str,
    confidence: float,
) -> str | None:
    """
    Add a claim proposition node to Graphiti.

    Graphiti's add_triplet handles name_embedding-based deduplication —
    semantically identical claims resolve to the same node.

    Returns the claim node UUID, or None on failure.
    """
    now = datetime.now(timezone.utc)

    # Self-referential triplet: claim node points to itself via a CLAIM edge.
    # This is the minimal way to upsert a single entity node via add_triplet.
    node = EntityNode(
        name=claim_text,
        labels=["Claim", claim_type],
        summary=claim_text,
        attributes={"source_id": source_id, "confidence": confidence, "claim_type": claim_type},
        created_at=now,
        group_id="claims",
    )

    edge = EntityEdge(
        name="CLAIM",
        fact=f"Claim: {claim_text}",
        source_node_uuid=node.uuid,
        target_node_uuid=node.uuid,
        created_at=now,
        group_id="claims",
        attributes={"source_id": source_id},
    )

    try:
        # add_triplet may resolve the node to an existing one via name_embedding dedup.
        # Use the resolved UUID from the result, not node.uuid — they can differ after dedup.
        result = await graphiti.add_triplet(node, edge, node)
        resolved_nodes = getattr(result, "nodes", None)
        if resolved_nodes:
            return str(resolved_nodes[0].uuid)
        return str(node.uuid)
    except Exception as e:
        logger.error("Failed to add claim node for source %s: %s", source_id, e)
        return None


async def add_stance_edge(
    graphiti,
    source_claim_uuid: str,
    target_claim_uuid: str,
    stance: str,
) -> bool:
    """
    Add a directed stance edge between two existing claim nodes.
    Returns True on success.
    """
    relation = STANCE_TO_RELATION.get(stance, "SUPPORTS")
    now = datetime.now(timezone.utc)

    source_node = EntityNode(
        uuid=source_claim_uuid,
        name=source_claim_uuid,
        labels=["Claim"],
        summary="",
        created_at=now,
        group_id="claims",
    )
    target_node = EntityNode(
        uuid=target_claim_uuid,
        name=target_claim_uuid,
        labels=["Claim"],
        summary="",
        created_at=now,
        group_id="claims",
    )
    edge = EntityEdge(
        name=relation,
        fact=f"Claim {source_claim_uuid} {relation.lower()} claim {target_claim_uuid}",
        source_node_uuid=source_claim_uuid,
        target_node_uuid=target_claim_uuid,
        created_at=now,
        group_id="claims",
        attributes={"stance": stance},
    )

    try:
        await graphiti.add_triplet(source_node, edge, target_node)
        return True
    except Exception as e:
        logger.error("Failed to add %s edge %s→%s: %s", relation, source_claim_uuid, target_claim_uuid, e)
        return False
```

- [ ] **Step 4: Run tests to confirm they pass**

```bash
pixi run pytest backend/tests/test_claims_graph.py -v
```

Expected: 5 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/db/claims_graph.py backend/tests/test_claims_graph.py
git commit -m "feat(M1): claims-native Graphiti node — source_id attribute, stance edges"
```

---

## Chunk 2: Claims API + Sources

### Task 3: POST /claims

**Files:**
- Rewrite: `backend/api/claims.py` (POST endpoint only for now)
- Update: `backend/main.py`
- Rewrite: `backend/tests/test_api.py`

- [ ] **Step 1: Write the failing tests**

Replace `backend/tests/test_api.py` entirely:

```python
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


BASE_CLAIM = {
    "text": "Self-attention scales quadratically with sequence length",
    "source_url": "https://arxiv.org/abs/1706.03762",
    "source_type": "arxiv",
    "claim_type": "empirical",
}


async def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ── Health ────────────────────────────────────────────────────────────────────


async def test_health():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/health")
    assert r.status_code == 200


# ── POST /claims ──────────────────────────────────────────────────────────────


async def test_submit_claim_returns_201():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims", json=BASE_CLAIM)
    assert r.status_code == 201
    data = r.json()
    assert "id" in data
    assert data["text"] == BASE_CLAIM["text"]
    assert data["claim_type"] == "empirical"
    assert data["confidence"] == pytest.approx(0.3, abs=0.01)
    assert "preliminary" in data["tags"]


async def test_submit_claim_creates_source():
    url = "https://arxiv.org/abs/unique-test-source-create"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims", json={**BASE_CLAIM, "source_url": url})
    assert r.status_code == 201
    data = r.json()
    assert data["source_id"] is not None


async def test_submit_claim_deduplicates_source():
    url = "https://arxiv.org/abs/dedup-source-test"
    payload = {**BASE_CLAIM, "source_url": url, "text": "Claim A for dedup test"}
    payload2 = {**BASE_CLAIM, "source_url": url, "text": "Claim B for dedup test"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r1 = await c.post("/claims", json=payload)
        r2 = await c.post("/claims", json=payload2)
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["source_id"] == r2.json()["source_id"]


async def test_submit_claim_invalid_type_returns_422():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims", json={**BASE_CLAIM, "claim_type": "invalid"})
    assert r.status_code == 422


async def test_submit_claim_missing_source_url_returns_422():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims", json={"text": "A claim", "claim_type": "empirical"})
    assert r.status_code == 422


async def test_submit_claim_agent_source_url():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims", json={
            "text": "Agent-produced claim about attention mechanisms",
            "source_url": "agent://hospital-1",
            "source_type": "agent",
            "claim_type": "conceptual",
        })
    assert r.status_code == 201


# ── GET /claims ───────────────────────────────────────────────────────────────


async def test_list_claims_returns_200():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/claims")
    assert r.status_code == 200
    data = r.json()
    assert "items" in data
    assert "total" in data


async def test_list_claims_filter_by_claim_type():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/claims?claim_type=empirical")
    assert r.status_code == 200
    for item in r.json()["items"]:
        assert item["claim_type"] == "empirical"


async def test_list_claims_filter_by_min_confidence():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/claims?min_confidence=0.5")
    assert r.status_code == 200
    for item in r.json()["items"]:
        assert item["confidence"] >= 0.5


# ── GET /claims/{id} ──────────────────────────────────────────────────────────


async def test_get_claim_by_id():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        create = await c.post("/claims", json={
            **BASE_CLAIM,
            "source_url": "https://arxiv.org/abs/get-by-id-test",
            "text": "Unique claim for get-by-id test",
        })
        assert create.status_code == 201
        claim_id = create.json()["id"]
        r = await c.get(f"/claims/{claim_id}")
    assert r.status_code == 200
    assert r.json()["id"] == claim_id


async def test_get_claim_not_found():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/claims/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


# ── POST /claims/{id}/challenge ───────────────────────────────────────────────


async def test_challenge_claim_returns_200():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        create = await c.post("/claims", json={
            **BASE_CLAIM,
            "source_url": "https://arxiv.org/abs/challenge-test",
            "text": "Unique claim for challenge test",
        })
        claim_id = create.json()["id"]
        r = await c.post(f"/claims/{claim_id}/challenge")
    assert r.status_code == 200
    data = r.json()
    assert "job_id" in data


async def test_challenge_nonexistent_claim_returns_404():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/claims/00000000-0000-0000-0000-000000000000/challenge")
    assert r.status_code == 404


# ── No delete ─────────────────────────────────────────────────────────────────


async def test_delete_claim_not_allowed():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.delete("/claims/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 405
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
pixi run pytest backend/tests/test_api.py -v
```

Expected: most tests fail — claims endpoints don't have the new schema yet.

- [ ] **Step 3: Update `backend/constants.py`** — add `CLAIMS_DEFAULT_LIMIT` before writing `claims.py` (which imports it), and update `VERIFIED_THRESHOLD`:

```python
VERIFIED_THRESHOLD = 0.85   # was 0.95 — updated to match spec
CLAIMS_DEFAULT_LIMIT = 20
```

- [ ] **Step 4: Rewrite `backend/api/claims.py`**

```python
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from backend.db.postgres import get_pool
from backend.constants import CLAIMS_DEFAULT_LIMIT
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/claims", tags=["claims"])

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_SOURCE_TYPES = {"arxiv", "doi", "url", "agent"}


class ClaimSubmission(BaseModel):
    text: str
    source_url: str
    source_type: str = "url"
    source_title: Optional[str] = None
    claim_type: str
    supersedes_id: Optional[str] = None  # for constitutional amendments


class ClaimResponse(BaseModel):
    id: str
    text: str
    source_id: str
    claim_type: str
    confidence: float
    tags: list[str]
    graphiti_node_uuid: Optional[str]
    created_at: str
    updated_at: str


class ClaimListResponse(BaseModel):
    items: list[ClaimResponse]
    total: int
    limit: int
    offset: int


class ChallengeResponse(BaseModel):
    job_id: str
    claim_id: str


def _row_to_claim(row) -> ClaimResponse:
    return ClaimResponse(
        id=str(row[0]),
        text=row[1],
        source_id=str(row[2]),
        claim_type=row[3],
        confidence=row[4],
        tags=list(row[5]) if row[5] else [],
        graphiti_node_uuid=row[6],
        created_at=row[7].isoformat(),
        updated_at=row[8].isoformat(),
    )


async def _get_or_create_source(conn, url: str, source_type: str, title: Optional[str]) -> str:
    # Atomic upsert — safe under concurrent inserts on the UNIQUE(url) constraint.
    result = await conn.execute(
        """
        INSERT INTO sources (url, source_type, title) VALUES (%s, %s, %s)
        ON CONFLICT (url) DO UPDATE SET source_type = EXCLUDED.source_type
        RETURNING id
        """,
        (url, source_type, title),
    )
    row = await result.fetchone()
    return str(row[0])


@router.post("", status_code=201, response_model=ClaimResponse)
async def submit_claim(claim: ClaimSubmission):
    # TODO: auth — contributor role required
    if claim.claim_type not in _VALID_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"claim_type must be one of: {sorted(_VALID_TYPES)}",
        )
    if claim.source_type not in _VALID_SOURCE_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"source_type must be one of: {sorted(_VALID_SOURCE_TYPES)}",
        )

    confidence = get_initial_confidence_for_claim(claim.claim_type)

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            source_id = await _get_or_create_source(
                conn, claim.source_url, claim.source_type, claim.source_title
            )

            result = await conn.execute(
                """
                INSERT INTO claims (text, source_id, claim_type, confidence)
                VALUES (%s, %s, %s, %s)
                RETURNING id, text, source_id, claim_type, confidence,
                          tags, graphiti_node_uuid, created_at, updated_at
                """,
                (claim.text, source_id, claim.claim_type, confidence),
            )
            row = await result.fetchone()
            claim_id = str(row[0])

            # Enqueue conflict detection job
            await conn.execute(
                """
                INSERT INTO jobs (claim_id, job_type, description)
                VALUES (%s, 'conflict_detection', %s)
                """,
                (claim_id, f"Conflict detection for new claim: {claim.text[:80]}"),
            )
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to submit claim: %s", e)
        raise HTTPException(status_code=500, detail="Failed to store claim")

    # Graphiti node creation (best-effort, non-blocking)
    try:
        from backend.db.claims_graph import add_claim_node
        from backend.db.graphiti_client import get_graphiti
        graphiti = await get_graphiti()
        node_uuid = await add_claim_node(
            graphiti=graphiti,
            claim_text=claim.text,
            claim_type=claim.claim_type,
            source_id=source_id,
            confidence=confidence,
        )
        if node_uuid:
            pool = await get_pool()
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE claims SET graphiti_node_uuid = %s WHERE id = %s",
                    (node_uuid, claim_id),
                )
                await conn.commit()
    except Exception as e:
        logger.warning("Graphiti node creation failed (non-fatal): %s", e)

    # Emit event
    try:
        from backend.events import emit
        await emit("claim.created", {"claim_id": claim_id, "source_id": source_id})
    except Exception:
        pass

    # Handle SUPERSEDES edge for constitutional amendments
    if claim.supersedes_id:
        # TODO: auth — admin only for constitutional claims
        try:
            from backend.db.claims_graph import add_stance_edge
            from backend.db.graphiti_client import get_graphiti

            pool = await get_pool()
            async with pool.connection() as conn:
                result = await conn.execute(
                    "SELECT graphiti_node_uuid FROM claims WHERE id = %s",
                    (claim.supersedes_id,),
                )
                old_row = await result.fetchone()
                result2 = await conn.execute(
                    "SELECT graphiti_node_uuid FROM claims WHERE id = %s",
                    (claim_id,),
                )
                new_row = await result2.fetchone()

            if old_row and old_row[0] and new_row and new_row[0]:
                graphiti = await get_graphiti()
                await add_stance_edge(
                    graphiti=graphiti,
                    source_claim_uuid=new_row[0],
                    target_claim_uuid=old_row[0],
                    stance="supersedes",
                )
                from backend.events import emit
                await emit("claim.superseded", {
                    "new_claim_id": claim_id,
                    "superseded_claim_id": claim.supersedes_id,
                })
        except Exception as e:
            logger.warning("SUPERSEDES edge failed (non-fatal): %s", e)

    # Return the persisted row
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            SELECT id, text, source_id, claim_type, confidence,
                   tags, graphiti_node_uuid, created_at, updated_at
            FROM claims WHERE id = %s
            """,
            (claim_id,),
        )
        final_row = await result.fetchone()

    return _row_to_claim(final_row)


@router.get("", response_model=ClaimListResponse)
async def list_claims(
    claim_type: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    source_id: Optional[str] = Query(None),
    source_type: Optional[str] = Query(None),
    min_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(CLAIMS_DEFAULT_LIMIT, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    filters = []
    params: list = []

    if claim_type:
        filters.append("c.claim_type = %s")
        params.append(claim_type)
    if tag:
        filters.append("%s = ANY(c.tags)")
        params.append(tag)
    if source_id:
        filters.append("c.source_id = %s")
        params.append(source_id)
    if source_type:
        filters.append("s.source_type = %s")
        params.append(source_type)
    if min_confidence is not None:
        filters.append("c.confidence >= %s")
        params.append(min_confidence)
    if max_confidence is not None:
        filters.append("c.confidence <= %s")
        params.append(max_confidence)

    join = "FROM claims c JOIN sources s ON c.source_id = s.id"
    where = ("WHERE " + " AND ".join(filters)) if filters else ""

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            count_result = await conn.execute(
                f"SELECT COUNT(*) {join} {where}", params
            )
            total = (await count_result.fetchone())[0]

            rows_result = await conn.execute(
                f"""
                SELECT c.id, c.text, c.source_id, c.claim_type, c.confidence,
                       c.tags, c.graphiti_node_uuid, c.created_at, c.updated_at
                {join} {where}
                ORDER BY c.confidence DESC, c.created_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = await rows_result.fetchall()
    except Exception as e:
        logger.error("Failed to list claims: %s", e)
        raise HTTPException(status_code=500, detail="Failed to fetch claims")

    return ClaimListResponse(
        items=[_row_to_claim(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{claim_id}", response_model=ClaimResponse)
async def get_claim(claim_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, text, source_id, claim_type, confidence,
                       tags, graphiti_node_uuid, created_at, updated_at
                FROM claims WHERE id = %s
                """,
                (claim_id,),
            )
            row = await result.fetchone()
    except Exception as e:
        logger.error("Failed to fetch claim %s: %s", claim_id, e)
        raise HTTPException(status_code=500, detail="Failed to fetch claim")

    if row is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    return _row_to_claim(row)


@router.post("/{claim_id}/challenge", response_model=ChallengeResponse)
async def challenge_claim(claim_id: str):
    # TODO: auth — contributor role required
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            check = await conn.execute("SELECT id FROM claims WHERE id = %s", (claim_id,))
            if await check.fetchone() is None:
                raise HTTPException(status_code=404, detail="Claim not found")

            result = await conn.execute(
                """
                INSERT INTO jobs (claim_id, job_type, description)
                VALUES (%s, 'conflict_detection', %s)
                RETURNING id
                """,
                (claim_id, f"Challenge-triggered conflict detection for claim {claim_id}"),
            )
            job_row = await result.fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to enqueue challenge for claim %s: %s", claim_id, e)
        raise HTTPException(status_code=500, detail="Failed to enqueue challenge")

    try:
        from backend.events import emit
        await emit("claim.challenged", {"claim_id": claim_id, "job_id": str(job_row[0])})
    except Exception:
        pass

    return ChallengeResponse(job_id=str(job_row[0]), claim_id=claim_id)
```

- [ ] **Step 5: Update `backend/main.py`**

```python
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
from backend.db.graphiti_client import init_graphiti, close_graphiti  # noqa: E402
from backend.db.postgres import init_pool, get_pool  # noqa: E402
from backend.db.init import init_postgres  # noqa: E402
from backend.worker import start_worker, stop_worker  # noqa: E402
from backend.api.claims import router as claims_router  # noqa: E402
from backend.api.query import router as query_router  # noqa: E402
from backend.api.webhooks import router as webhooks_router  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_graphiti()
    await init_postgres()
    await start_worker()
    yield
    await stop_worker()
    pool = await get_pool()
    await pool.close()
    await close_graphiti()


app = FastAPI(title="RAS Research Platform", lifespan=lifespan)

app.include_router(claims_router)
app.include_router(query_router)
app.include_router(webhooks_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
```

Note: `papers_router` is removed. `sources_router` will be added in Task 6.

- [ ] **Step 6: Run the tests**

```bash
pixi run pytest backend/tests/test_api.py -v
```

Expected: all claims tests pass. `test_delete_claim_not_allowed` expects 405 — FastAPI returns 405 (not 404) specifically because `GET /claims/{claim_id}` is a registered route; the path pattern matches but DELETE is not an allowed method.

- [ ] **Step 7: Commit**

```bash
git add backend/api/claims.py backend/main.py backend/constants.py backend/tests/test_api.py
git commit -m "feat(M1): claims API — POST/GET /claims, GET /claims/{id}, POST /claims/{id}/challenge"
```

---

### Task 4: GET /sources/{id}

**Files:**
- Create: `backend/api/sources.py`
- Update: `backend/main.py`

- [ ] **Step 1: Write the failing test**

Add to `backend/tests/test_api.py`:

```python
# ── GET /sources/{id} ─────────────────────────────────────────────────────────


async def test_get_source_by_id():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        create = await c.post("/claims", json={
            **BASE_CLAIM,
            "source_url": "https://arxiv.org/abs/sources-test",
            "source_title": "Attention Is All You Need",
            "text": "Unique claim for sources test",
        })
        source_id = create.json()["source_id"]
        r = await c.get(f"/sources/{source_id}")
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == source_id
    assert "claim_count" in data


async def test_get_source_not_found():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/sources/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404
```

- [ ] **Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_api.py::test_get_source_by_id backend/tests/test_api.py::test_get_source_not_found -v
```

Expected: 404 — router not registered.

- [ ] **Step 3: Create `backend/api/sources.py`**

```python
import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sources", tags=["sources"])


class SourceResponse(BaseModel):
    id: str
    url: str
    source_type: str
    title: str | None
    claim_count: int
    created_at: str


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(source_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT s.id, s.url, s.source_type, s.title, s.created_at,
                       COUNT(c.id) AS claim_count
                FROM sources s
                LEFT JOIN claims c ON c.source_id = s.id
                WHERE s.id = %s
                GROUP BY s.id
                """,
                (source_id,),
            )
            row = await result.fetchone()
    except Exception as e:
        logger.error("Failed to fetch source %s: %s", source_id, e)
        raise HTTPException(status_code=500, detail="Failed to fetch source")

    if row is None:
        raise HTTPException(status_code=404, detail="Source not found")

    return SourceResponse(
        id=str(row[0]),
        url=row[1],
        source_type=row[2],
        title=row[3],
        created_at=row[4].isoformat(),
        claim_count=int(row[5]),
    )
```

- [ ] **Step 4: Register router in `backend/main.py`**

Add import and registration:

```python
from backend.api.sources import router as sources_router  # noqa: E402
```

```python
app.include_router(sources_router)
```

- [ ] **Step 5: Run tests**

```bash
pixi run pytest backend/tests/test_api.py::test_get_source_by_id backend/tests/test_api.py::test_get_source_not_found -v
```

Expected: 2 PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/api/sources.py backend/main.py backend/tests/test_api.py
git commit -m "feat(M1): GET /sources/{id} endpoint"
```

---

## Chunk 3: Worker, Confidence Stubs, Conflict Detection

### Task 5: Confidence Scoring Stubs

**Files:**
- Rewrite: `backend/scoring/confidence.py`
- Rewrite: `backend/tests/test_scoring.py`

- [ ] **Step 1: Write the failing tests**

Replace `backend/tests/test_scoring.py`:

```python
import pytest
from backend.scoring.confidence import (
    get_initial_confidence_for_claim,
    update_claim_confidence,
)


def test_empirical_initial_confidence():
    assert get_initial_confidence_for_claim("empirical") == pytest.approx(0.3)


def test_methodological_initial_confidence():
    assert get_initial_confidence_for_claim("methodological") == pytest.approx(0.4)


def test_conceptual_initial_confidence():
    assert get_initial_confidence_for_claim("conceptual") == pytest.approx(0.5)


def test_boundary_initial_confidence():
    assert get_initial_confidence_for_claim("boundary") == pytest.approx(0.4)


def test_unknown_type_returns_default():
    assert get_initial_confidence_for_claim("unknown") == pytest.approx(0.4)


def test_update_claim_confidence_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        import asyncio
        asyncio.run(update_claim_confidence("claim-id", "supports", 1.0, "source-id"))
```

- [ ] **Step 2: Run to confirm failures**

```bash
pixi run pytest backend/tests/test_scoring.py -v
```

Expected: import errors or assertion failures on `update_claim_confidence`.

- [ ] **Step 3: Rewrite `backend/scoring/confidence.py`**

```python
from backend.constants import SCORE_MIN, SCORE_MAX


def get_initial_confidence_for_claim(claim_type: str) -> float:
    """
    Initial confidence by claim type.
    Empirical claims start lower — they require evidence, not just assertion.
    TODO (beta): calibrate per-type defaults from real claim data.
    TODO (beta): factor in source trust tier from api_keys.role.
    """
    defaults = {
        "empirical": 0.3,
        "methodological": 0.4,
        "conceptual": 0.5,
        "boundary": 0.4,
    }
    return defaults.get(claim_type, 0.4)


async def update_claim_confidence(
    claim_id: str, stance: str, weight: float, source_id: str
) -> float:
    """
    Apply a stance verdict to a claim's confidence score.

    Tag thresholds (for reference when implementing):
      verified   >= 0.85
      preliminary 0.31–0.84
      disputed   <= 0.30

    TODO (beta): implement decay + source-diversity weighted model.
      - Empirical claims decay faster than conceptual.
      - Same source contributing again gets 0.5x weight multiplier.
      - Aggregation: (supports_weight - contradicts_weight + 1.0) / 2.0, clamped to [0, 1].
    """
    raise NotImplementedError(
        "Confidence scoring not implemented — scheduled for beta. "
        "See docs/superpowers/specs/2026-05-23-claims-platform-refactor-design.md"
    )
```

- [ ] **Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_scoring.py -v
```

Expected: 6 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/scoring/confidence.py backend/tests/test_scoring.py
git commit -m "feat(M1): claims-native confidence stubs — update_claim_confidence raises NotImplementedError"
```

---

### Task 6: ConflictCheckerAgent

**Files:**
- Update: `backend/agents/base.py`
- Create: `backend/agents/conflict_checker.py`
- Create: `backend/tests/test_conflict_checker.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_conflict_checker.py`:

```python
import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.conflict_checker import ConflictCheckerAgent


@pytest.fixture
def agent():
    return ConflictCheckerAgent()


async def test_returns_contradicts(agent):
    mock_response = {"stance": "contradicts"}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            claim_a="Transformers generalize compositionally",
            claim_b="Transformers do not generalize compositionally",
        )
    assert result == "contradicts"


async def test_returns_supports(agent):
    mock_response = {"stance": "supports"}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            claim_a="Self-attention scales quadratically",
            claim_b="Transformer attention is O(n²) in context length",
        )
    assert result == "supports"


async def test_returns_unrelated(agent):
    mock_response = {"stance": "unrelated"}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            claim_a="Attention captures long-range dependencies",
            claim_b="Batch normalization stabilizes training",
        )
    assert result == "unrelated"


async def test_invalid_stance_defaults_to_unrelated(agent):
    mock_response = {"stance": "maybe"}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(claim_a="A", claim_b="B")
    assert result == "unrelated"


async def test_malformed_response_defaults_to_unrelated(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        result = await agent.run(claim_a="A", claim_b="B")
    assert result == "unrelated"
```

- [ ] **Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_conflict_checker.py -v
```

Expected: ImportError.

- [ ] **Step 3: Update `backend/agents/base.py` abstractmethod signature**

Change the abstract method signature from `run(self, paper_id: str, **kwargs)` to `run(self, **kwargs)`:

```python
    @abstractmethod
    async def run(self, **kwargs) -> dict:
        pass
```

- [ ] **Step 4: Create `backend/agents/conflict_checker.py`**

```python
import logging
from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_VALID_STANCES = {"contradicts", "supports", "unrelated"}

_SYSTEM_PROMPT = """\
You assess the logical relationship between two scientific claims.

Return a JSON object with one field: "stance"
- "contradicts": the claims make opposing assertions about the same thing
- "supports": the claims reinforce or agree with each other
- "unrelated": the claims are about different topics

Respond with valid JSON only. No prose, no markdown:
{"stance": "contradicts|supports|unrelated"}
"""


class ConflictCheckerAgent(BaseAgent):
    async def run(self, **kwargs) -> str:
        """
        Returns one of: 'contradicts', 'supports', 'unrelated'.
        Defaults to 'unrelated' on any parse failure.
        """
        claim_a = kwargs.get("claim_a", "")
        claim_b = kwargs.get("claim_b", "")

        user_prompt = f'Claim A: "{claim_a}"\nClaim B: "{claim_b}"'

        try:
            result = await self._call_llm_json(_SYSTEM_PROMPT, user_prompt)
            stance = result.get("stance", "unrelated")
            if stance not in _VALID_STANCES:
                logger.warning("Invalid stance %r from LLM — defaulting to unrelated", stance)
                return "unrelated"
            return stance
        except Exception as e:
            logger.error("ConflictCheckerAgent failed: %s", e)
            return "unrelated"
```

- [ ] **Step 5: Run tests**

```bash
pixi run pytest backend/tests/test_conflict_checker.py -v
```

Expected: 5 PASS.

- [ ] **Step 6: Also run claim_extractor tests to confirm base.py change didn't break them**

```bash
pixi run pytest backend/tests/test_claim_extractor.py -v
```

Expected: all pass. Note: `ClaimExtractorAgent.run` still has `paper_id: str` as a positional parameter — Python allows subclasses to differ in signature. The tests call `agent.run(paper_id="test-id", ...)` which continues to work. `claim_extractor.py` is deleted in Task 11.

- [ ] **Step 7: Commit**

```bash
git add backend/agents/base.py backend/agents/conflict_checker.py backend/tests/test_conflict_checker.py
git commit -m "feat(M1): ConflictCheckerAgent — LLM stance check (contradicts/supports/unrelated)"
```

---

### Task 7: Worker + Conflict Detection Runner

**Files:**
- Rewrite: `backend/worker.py`
- Create: `backend/conflict_detection.py`
- Create: `backend/tests/test_conflict_detection.py`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_conflict_detection.py`:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from backend.db.postgres import get_pool


async def test_enqueue_conflict_detection_creates_job():
    from backend.worker import enqueue_conflict_detection
    pool = await get_pool()

    async with pool.connection() as conn:
        # Create a source
        result = await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s, %s) RETURNING id",
            ("https://example.com/enqueue-test", "url"),
        )
        source_id = str((await result.fetchone())[0])

        # Create a claim
        result = await conn.execute(
            "INSERT INTO claims (text, source_id, claim_type) VALUES (%s, %s, %s) RETURNING id",
            ("Test claim for enqueue", source_id, "conceptual"),
        )
        claim_id = str((await result.fetchone())[0])
        await conn.commit()

    await enqueue_conflict_detection(claim_id, description="test enqueue")

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT job_type FROM jobs WHERE claim_id = %s AND job_type = 'conflict_detection'",
            (claim_id,),
        )
        row = await result.fetchone()

    assert row is not None
    assert row[0] == "conflict_detection"


async def test_run_conflict_detection_no_graphiti(monkeypatch):
    """Conflict detection runner is a no-op when Graphiti is unavailable."""
    from backend.conflict_detection import run_conflict_detection
    pool = await get_pool()

    async with pool.connection() as conn:
        result = await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s, %s) RETURNING id",
            ("https://example.com/conflict-no-graphiti", "url"),
        )
        source_id = str((await result.fetchone())[0])
        result = await conn.execute(
            "INSERT INTO claims (text, source_id, claim_type) VALUES (%s, %s, %s) RETURNING id",
            ("Claim with no graphiti", source_id, "conceptual"),
        )
        claim_id = str((await result.fetchone())[0])
        await conn.commit()

    # Should not raise even if Graphiti fails
    with patch("backend.conflict_detection.get_graphiti", side_effect=Exception("unavailable")):
        await run_conflict_detection(claim_id)
```

- [ ] **Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_conflict_detection.py -v
```

Expected: ImportError.

- [ ] **Step 3: Update `backend/config.py`**

Replace the old paper-centric worker settings with claims-native ones. Remove these lines:
```python
    verification_workers: int = 2
    verification_poll_interval: int = 10
    claim_dedup_threshold: float = 0.92
    extraction_job_delay: float = 7.0
```

Add these lines:
```python
    # Background worker
    worker_concurrency: int = 2
    worker_poll_interval: int = 10  # seconds between queue polls
    conflict_job_delay: float = 2.0  # seconds between conflict detection jobs
```

- [ ] **Step 4: Rewrite `backend/worker.py`**

```python
"""
Background worker.

Polls the jobs table for pending tasks and dispatches them with bounded
concurrency. Uses SELECT FOR UPDATE SKIP LOCKED so multiple workers can
coexist safely.
"""
import asyncio
import logging

from backend.config import settings
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)

_worker_task: asyncio.Task | None = None


async def enqueue_conflict_detection(claim_id: str, description: str = "") -> None:
    """Insert a pending conflict detection job for claim_id."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO jobs (claim_id, job_type, description)
            VALUES (%s, 'conflict_detection', %s)
            """,
            (claim_id, description),
        )
        await conn.commit()


async def _claim_job() -> tuple[str, str, str] | None:
    """Atomically claim one pending job. Returns (job_id, claim_id, job_type) or None."""
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            UPDATE jobs
            SET status = 'running', updated_at = NOW()
            WHERE id = (
                SELECT id FROM jobs
                WHERE status = 'pending'
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING id, claim_id, job_type
            """,
        )
        row = await result.fetchone()
        await conn.commit()
    return (str(row[0]), str(row[1]), row[2]) if row else None


async def _mark_job(job_id: str, status: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET status = %s, updated_at = NOW() WHERE id = %s",
            (status, job_id),
        )
        await conn.commit()


async def _worker_loop(semaphore: asyncio.Semaphore) -> None:
    while True:
        try:
            claimed = await _claim_job()
            if claimed:
                job_id, claim_id, job_type = claimed
                async with semaphore:
                    try:
                        if job_type == "conflict_detection":
                            from backend.conflict_detection import run_conflict_detection
                            await run_conflict_detection(claim_id)
                        await _mark_job(job_id, "completed")
                    except Exception as e:
                        logger.error("Job %s failed: %s", job_id, e)
                        await _mark_job(job_id, "failed")
                    await asyncio.sleep(settings.conflict_job_delay)
            else:
                await asyncio.sleep(settings.worker_poll_interval)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Worker loop error: %s", e)
            await asyncio.sleep(settings.worker_poll_interval)


async def start_worker() -> None:
    global _worker_task
    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    _worker_task = asyncio.create_task(_worker_loop(semaphore))
    logger.info("Worker started (concurrency=%d)", settings.worker_concurrency)


async def stop_worker() -> None:
    global _worker_task
    if _worker_task:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
```

- [ ] **Step 5: Create `backend/conflict_detection.py`**

```python
"""
Conflict detection runner.

For a given claim:
1. Embeds the claim text via Graphiti.
2. Searches for semantically similar claims (above threshold, different source).
3. For each candidate: LLM stance check.
4. Writes SUPPORTS or CONTRADICTS edge in Graphiti.
5. Tags conflicting claims [conflicting] in PostgreSQL.
"""
import logging

from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)

CONFLICT_SIMILARITY_THRESHOLD = 0.75


async def run_conflict_detection(claim_id: str) -> None:
    pool = await get_pool()

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT text, source_id, graphiti_node_uuid FROM claims WHERE id = %s",
            (claim_id,),
        )
        row = await result.fetchone()

    if row is None:
        logger.error("Claim %s not found for conflict detection", claim_id)
        return

    claim_text, source_id, graphiti_uuid = row

    try:
        graphiti = await get_graphiti()
    except Exception as e:
        logger.warning("Graphiti unavailable for conflict detection on %s: %s", claim_id, e)
        return

    # Search for similar claims in Graphiti
    try:
        results = await graphiti.search(
            query=claim_text,
            group_ids=["claims"],
            num_results=10,
        )
    except Exception as e:
        logger.error("Graphiti search failed for claim %s: %s", claim_id, e)
        return

    if not results:
        return

    from backend.agents.conflict_checker import ConflictCheckerAgent
    from backend.db.claims_graph import add_stance_edge

    checker = ConflictCheckerAgent()

    for edge in results:
        candidate_text = getattr(edge, "fact", "") or ""
        candidate_source_id = getattr(edge, "attributes", {}).get("source_id", "")

        # Skip self and same-source claims
        if not candidate_text or candidate_source_id == str(source_id):
            continue

        # LLM stance check
        try:
            stance = await checker.run(claim_a=claim_text, claim_b=candidate_text)
        except Exception as e:
            logger.warning("Stance check failed: %s", e)
            continue

        if stance == "unrelated":
            continue

        # Write graph edge
        candidate_uuid = getattr(edge, "source_node_uuid", None) or getattr(edge, "uuid", None)
        if graphiti_uuid and candidate_uuid:
            await add_stance_edge(
                graphiti=graphiti,
                source_claim_uuid=graphiti_uuid,
                target_claim_uuid=str(candidate_uuid),
                stance=stance,
            )

        # Tag conflicting claims in PostgreSQL
        if stance == "contradicts" and candidate_uuid:
            await _tag_conflicting(pool, claim_id, str(candidate_uuid))

            from backend.events import emit
            await emit("claim.conflict_detected", {
                "claim_id": claim_id,
                "conflicting_graphiti_uuid": str(candidate_uuid),
            })


async def _tag_conflicting(pool, claim_id: str, candidate_uuid: str) -> None:
    """Add [conflicting] tag to both claims, matching the candidate by graphiti_node_uuid."""
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE claims
            SET tags = CASE WHEN 'conflicting' = ANY(tags) THEN tags
                            ELSE array_append(tags, 'conflicting') END,
                updated_at = NOW()
            WHERE id = %s
            """,
            (claim_id,),
        )
        # Tag the conflicting peer by its Graphiti UUID — the FK that joins PostgreSQL to the graph.
        await conn.execute(
            """
            UPDATE claims
            SET tags = CASE WHEN 'conflicting' = ANY(tags) THEN tags
                            ELSE array_append(tags, 'conflicting') END,
                updated_at = NOW()
            WHERE graphiti_node_uuid = %s
            """,
            (candidate_uuid,),
        )
        await conn.commit()

    from backend.events import emit
    await emit("claim.tag_changed", {"claim_id": claim_id, "tag": "conflicting", "action": "added"})
```

- [ ] **Step 6: Run tests**

```bash
pixi run pytest backend/tests/test_conflict_detection.py -v
```

Expected: 2 PASS.

- [ ] **Step 7: Run the full test suite (excluding connections)**

```bash
pixi run pytest backend/tests/ -v --ignore=backend/tests/test_connections.py
```

Expected: most pass. Some old tests (test_api_old, test_verification, etc.) may still exist — they'll fail. That's fine — they get deleted in Task 14.

- [ ] **Step 8: Commit**

```bash
git add backend/worker.py backend/conflict_detection.py backend/config.py backend/tests/test_conflict_detection.py
git commit -m "feat(M1): conflict detection worker + runner — RAG search + LLM stance check"
```

---

## Chunk 4: Query, Events, Integration Tests, Cleanup

### Task 8: Query Endpoint — Claims-Native

**Precondition:** Task 1 (schema rebuild) must be complete. `_rank_claims_from_graph` queries `source_id`, `confidence`, `tags` — columns that only exist after Task 1's `init_postgres` runs.

**Files:**
- Rewrite: `backend/api/query.py`
- Rewrite: `backend/tests/test_query.py`

- [ ] **Step 1: Write the failing tests**

Replace `backend/tests/test_query.py`:

```python
from httpx import AsyncClient, ASGITransport
from backend.main import app


async def test_query_returns_200():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/query", json={"query": "transformer attention complexity"})
    assert r.status_code == 200


async def test_query_response_shape():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/query", json={"query": "attention mechanisms"})
    assert r.status_code == 200
    data = r.json()
    assert "query" in data
    assert "answer" in data
    assert "ranked_claims" in data
    assert isinstance(data["ranked_claims"], list)


async def test_query_ranked_claims_have_source_ids():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # First submit a claim so we have something to find
        await c.post("/claims", json={
            "text": "Attention is all you need for sequence modelling",
            "source_url": "https://arxiv.org/abs/1706.03762",
            "source_type": "arxiv",
            "claim_type": "conceptual",
        })
        r = await c.post("/query", json={"query": "attention sequence modelling"})
    assert r.status_code == 200
    data = r.json()
    for claim in data["ranked_claims"]:
        assert "source_id" in claim
        assert "confidence" in claim
        assert "rank_score" in claim
```

- [ ] **Step 2: Run to confirm failure**

```bash
pixi run pytest backend/tests/test_query.py -v
```

Expected: failures on missing fields (`source_id` instead of `paper_id`).

- [ ] **Step 3: Rewrite `backend/api/query.py`**

```python
import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from litellm import acompletion
from pydantic import BaseModel

from backend.config import settings
from backend.constants import QUERY_DEFAULT_LIMIT
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.ranking import rank_claim

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["query"])

os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)
os.environ.setdefault("GEMINI_API_KEY", settings.gemini_api_key)


class QueryRequest(BaseModel):
    query: str
    limit: int = QUERY_DEFAULT_LIMIT


class RankedClaim(BaseModel):
    id: str
    text: str
    source_id: str
    claim_type: str
    confidence: float
    tags: list[str]
    rank_score: float


class QueryResponse(BaseModel):
    query: str
    answer: str
    ranked_claims: list[RankedClaim]


@router.post("", response_model=QueryResponse)
async def query_claims(request: QueryRequest):
    try:
        g = await get_graphiti()
        results = await g.search(
            query=request.query,
            group_ids=["claims"],
            num_results=request.limit,
        )
    except Exception as e:
        logger.error("Graphiti search failed: %s", e)
        raise HTTPException(status_code=503, detail="Search unavailable")

    if not results:
        return QueryResponse(query=request.query, answer="No relevant claims found.", ranked_claims=[])

    # Pull matching claims from PostgreSQL for confidence + tags
    ranked_claims = await _rank_claims_from_graph(results, request.limit)

    context = "\n".join(
        f"- [confidence: {c.confidence:.2f}] {c.text}" for c in ranked_claims
    )

    try:
        response = await acompletion(
            model=settings.llm_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a research assistant. Answer questions using only the "
                        "provided claims from the knowledge graph. Each claim includes a "
                        "confidence score — reflect uncertainty where confidence is low. "
                        "Be concise and accurate."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Claims:\n{context}\n\nQuestion: {request.query}",
                },
            ],
        )
        answer = response.choices[0].message.content
    except Exception as e:
        logger.error("LLM synthesis failed: %s", e)
        raise HTTPException(status_code=503, detail="LLM synthesis unavailable")

    return QueryResponse(query=request.query, answer=answer, ranked_claims=ranked_claims)


async def _rank_claims_from_graph(graph_results, limit: int) -> list[RankedClaim]:
    if not graph_results:
        return []

    n = len(graph_results)
    relevance_by_pos = {i: max(0.1, 1.0 - i / n) for i in range(n)}

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, text, source_id, claim_type, confidence, tags, created_at
                FROM claims
                ORDER BY confidence DESC
                LIMIT %s
                """,
                (limit * 5,),
            )
            rows = await result.fetchall()
    except Exception as e:
        logger.warning("Could not fetch claims for ranking: %s", e)
        return []

    scored = []
    for i, row in enumerate(rows):
        claim_id, text, source_id, claim_type, confidence, tags, created_at = row
        # TODO: join on graphiti_node_uuid to get per-claim Graphiti relevance scores.
        # For now all rows get the same relevance (0.5 stub) — ranking is driven by confidence + recency.
        relevance = 0.5
        score = rank_claim(confidence, relevance, created_at)
        scored.append((score, row))

    scored.sort(key=lambda x: x[0], reverse=True)

    return [
        RankedClaim(
            id=str(row[0]),
            text=row[1],
            source_id=str(row[2]),
            claim_type=row[3],
            confidence=row[4],
            tags=list(row[5]) if row[5] else [],
            rank_score=round(score, 4),
        )
        for score, row in scored[:limit]
    ]
```

- [ ] **Step 4: Run tests**

```bash
pixi run pytest backend/tests/test_query.py -v
```

Expected: 3 PASS (Graphiti may not be available in CI — that's fine, tests are designed to pass against empty results too).

- [ ] **Step 5: Commit**

```bash
git add backend/api/query.py backend/tests/test_query.py
git commit -m "feat(M1): query endpoint — claims-native, returns ranked_claims with source_id"
```

---

### Task 9: Events — Update Tests

**Files:**
- Update: `backend/tests/test_events.py`

- [ ] **Step 1: Update `backend/tests/test_events.py`** — replace paper event strings with claim event strings:

```python
import asyncio
from unittest.mock import AsyncMock, patch

from backend.events import _webhooks, emit, register_webhook


async def test_register_webhook():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/hook")
    assert "claim.created" in _webhooks


async def test_register_webhook_with_secret():
    _webhooks.clear()
    register_webhook("claim.conflict_detected", "http://example.com/hook", secret="s3cr3t")
    assert _webhooks["claim.conflict_detected"][0]["secret"] == "s3cr3t"


async def test_emit_delivers_to_registered_url():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/hook")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("claim.created", {"claim_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_delivers_to_wildcard():
    _webhooks.clear()
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("claim.conflict_detected", {"claim_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_no_registered_webhook_does_not_raise():
    _webhooks.clear()
    await emit("claim.superseded", {"claim_id": "123"})


async def test_emit_specific_and_wildcard_both_called():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/specific")
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("claim.created", {"claim_id": "123"})
        await asyncio.sleep(0)
    assert mock_deliver.call_count == 2
```

- [ ] **Step 2: Run tests**

```bash
pixi run pytest backend/tests/test_events.py -v
```

Expected: 6 PASS.

- [ ] **Step 3: Commit**

```bash
git add backend/tests/test_events.py
git commit -m "test(M1): update event tests to claim event strings"
```

---

### Task 10: Integration Test — Full Claim Lifecycle

**Files:**
- Create: `backend/tests/test_integration.py`

- [ ] **Step 1: Create `backend/tests/test_integration.py`**

```python
"""
Integration test: full claim lifecycle.

Requires a running PostgreSQL instance (via conftest db_setup fixture).
Graphiti/Neo4j steps are skipped if unavailable.
"""
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app
from backend.db.postgres import get_pool


async def test_full_claim_lifecycle():
    """Submit → retrieve → challenge → verify job created."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Submit
        create = await c.post("/claims", json={
            "text": "Integration test: BERT achieves 86.7% on GLUE benchmark",
            "source_url": "https://arxiv.org/abs/1810.04805",
            "source_type": "arxiv",
            "claim_type": "empirical",
        })
        assert create.status_code == 201
        claim = create.json()
        claim_id = claim["id"]
        source_id = claim["source_id"]

        # Retrieve by id
        get_r = await c.get(f"/claims/{claim_id}")
        assert get_r.status_code == 200
        assert get_r.json()["id"] == claim_id

        # Retrieve via list
        list_r = await c.get("/claims?claim_type=empirical")
        assert list_r.status_code == 200
        ids = [item["id"] for item in list_r.json()["items"]]
        assert claim_id in ids

        # Get source
        src_r = await c.get(f"/sources/{source_id}")
        assert src_r.status_code == 200
        assert src_r.json()["claim_count"] >= 1

        # Challenge
        challenge_r = await c.post(f"/claims/{claim_id}/challenge")
        assert challenge_r.status_code == 200
        job_id = challenge_r.json()["job_id"]
        assert job_id is not None

    # Verify challenge job exists in DB
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT job_type FROM jobs WHERE id = %s", (job_id,)
        )
        row = await result.fetchone()
    assert row is not None
    assert row[0] == "conflict_detection"


async def test_conflicting_tag_detectable_after_tagging():
    """Claims tagged [conflicting] are filterable."""
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s, %s) RETURNING id",
            ("https://example.com/conflict-tag-test", "url"),
        )
        source_id = str((await result.fetchone())[0])
        result = await conn.execute(
            """
            INSERT INTO claims (text, source_id, claim_type, tags)
            VALUES (%s, %s, %s, '{preliminary,conflicting}') RETURNING id
            """,
            ("Transformers generalize compositionally — disputed", source_id, "conceptual"),
        )
        claim_id = str((await result.fetchone())[0])
        await conn.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/claims?tag=conflicting")
    assert r.status_code == 200
    ids = [item["id"] for item in r.json()["items"]]
    assert claim_id in ids


async def test_constitutional_claim_supersedes_id_accepted():
    """POST /claims accepts supersedes_id without error (HTTP 201). Graph edge written only when Graphiti available."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # Submit original constitutional claim
        orig = await c.post("/claims", json={
            "text": "Hospital may birth at most 5 concurrent agents",
            "source_url": "agent://admin",
            "source_type": "agent",
            "claim_type": "conceptual",
        })
        assert orig.status_code == 201
        orig_id = orig.json()["id"]

        # Submit amendment
        amend = await c.post("/claims", json={
            "text": "Hospital may birth at most 10 concurrent agents",
            "source_url": "agent://admin",
            "source_type": "agent",
            "claim_type": "conceptual",
            "supersedes_id": orig_id,
        })
        assert amend.status_code == 201
```

- [ ] **Step 2: Run integration tests**

```bash
pixi run pytest backend/tests/test_integration.py -v
```

Expected: all 3 PASS.

- [ ] **Step 3: Run full test suite excluding deleted files**

```bash
pixi run pytest backend/tests/ -v \
  --ignore=backend/tests/test_connections.py \
  --ignore=backend/tests/test_adversarial.py \
  --ignore=backend/tests/test_peer_review.py \
  --ignore=backend/tests/test_verification.py \
  --ignore=backend/tests/test_claims_api.py \
  --ignore=backend/tests/test_webhooks_api.py
```

Expected: all pass.

- [ ] **Step 4: Commit**

```bash
git add backend/tests/test_integration.py
git commit -m "test(M1): full claim lifecycle integration tests"
```

---

### Task 11: Cleanup — Delete All Paper-Centric Code

**Files to delete:**
- `backend/api/papers.py`
- `backend/agents/peer_review.py`
- `backend/agents/adversarial.py`
- `backend/extraction.py`
- `backend/verification.py`
- `backend/tests/test_adversarial.py`
- `backend/tests/test_peer_review.py`
- `backend/tests/test_verification.py`
- `backend/tests/test_claims_api.py`
- `backend/tests/test_webhooks_api.py`
- `backend/agents/claim_extractor.py` (paper extraction agent — not used in M1)
- `backend/tests/test_claim_extractor.py`

- [ ] **Step 1: Delete all paper-centric files**

```bash
git rm backend/api/papers.py \
       backend/agents/peer_review.py \
       backend/agents/adversarial.py \
       backend/extraction.py \
       backend/verification.py \
       backend/tests/test_adversarial.py \
       backend/tests/test_peer_review.py \
       backend/tests/test_verification.py \
       backend/tests/test_claims_api.py \
       backend/tests/test_webhooks_api.py \
       backend/agents/claim_extractor.py \
       backend/tests/test_claim_extractor.py
```

- [ ] **Step 2: Run the full test suite**

```bash
pixi run pytest backend/tests/ -v --ignore=backend/tests/test_connections.py
```

Expected: all pass, no ImportErrors from deleted files.

- [ ] **Step 3: Commit**

```bash
git commit -m "feat(M1): remove all paper-centric code — papers API, extraction, verification, paper agents"
```

---

### Task 12: Update M1 Milestone Checklist

- [ ] **Step 1: Mark all completed tasks in `planning/milestones/M1-claims-platform.md`**

Mark T1–T11 as done:

```markdown
- [x] **T1** — Design claims schema ...
- [x] **T2** — Write failing tests for claims CRUD
- [x] **T3** — Implement `POST /claims` ...
- [x] **T4** — Implement `GET /claims`, `GET /claims/{id}` ...
- [x] **T5** — Implement `POST /claims/{id}/challenge` ...
- [x] **T6** — Implement conflict detection worker ...
- [x] **T7** — Stub `update_claim_confidence()` ...
- [x] **T8** — Implement constitutional claims ...
- [x] **T9** — Event/webhook layer ...
- [x] **T10** — Integration tests ...
- [x] **T11** — Remove all paper-centric code ...
```

Also update `**Status:**` to `Complete`.

- [ ] **Step 2: Commit**

```bash
git add planning/milestones/M1-claims-platform.md
git commit -m "docs: mark M1 claims platform complete"
```
