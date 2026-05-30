# Canonical Claims & Source-Aware Dedup — Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild M1 around **canonical claims** — one claim node per distinct meaning, with sources attached many-to-one, identity resolved by embedding retrieval + an LLM equivalence verdict (logged and reversible), graph nodes created after resolution, and all paper-centric code removed.

**Architecture:** Schema-first. `claims` is the canonical unit; `claim_sources` holds many-to-one provenance; `claim_merges` is the audit log. `POST /claims` stores a `pending` claim fast and enqueues a `resolve` job; the worker runs embedding retrieval → 4-way stance check (`equivalent|supports|contradicts|unrelated`), merging pending claims into a canonical (tombstone, no delete) or creating a node + inferring `SUPPORTS`/`CONTRADICTS` edges. Confidence is stubbed. Init is idempotent (`CREATE TABLE IF NOT EXISTS`); the one-time papers hard-cut is an explicit `pixi run db-reset`.

**Tech Stack:** FastAPI, PostgreSQL (psycopg3 async pool), Graphiti + Neo4j, LiteLLM, pytest (pytest-asyncio).

**Design spec:** `docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md`

**Branch/worktree note:** Execute in a fresh worktree off `feat/claims-platform` (which carries the design docs). The existing `feat/m1-claims-impl` worktree holds the *superseded* old-schema Task 1 and must be reconciled (delete + fresh worktree, salvaging only the `db_available` conftest fixture — included in Task 1 here) before execution begins.

---

## File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `backend/db/init.py` | Rewrite | Idempotent `CREATE IF NOT EXISTS` for sources, claims, claim_sources, claim_merges, jobs, api_keys; plus `reset_postgres()` (FK-safe drops) for the hard cut |
| `scripts/db_reset.py` | Create | One-shot: `reset_postgres()` + `init_postgres()` |
| `pixi.toml` | Modify | Add `db-reset` task |
| `backend/db/claims_graph.py` | Rewrite | `add_claim_node` (direct node save, no self-edge), `add_stance_edge`, `STANCE_TO_RELATION` |
| `backend/constants.py` | Modify | `VERIFIED_THRESHOLD=0.85`, `STANCE_SIMILARITY_THRESHOLD=0.75`, `CLAIMS_DEFAULT_LIMIT`, `QUERY_DEFAULT_LIMIT` |
| `backend/config.py` | Modify | Claims-native worker settings (drop paper settings) |
| `backend/scoring/confidence.py` | Rewrite | `get_initial_confidence_for_claim`, `update_claim_confidence` raises `NotImplementedError` |
| `backend/api/claims.py` | Rewrite | `POST /claims`, `GET /claims`, `GET /claims/{id}`, `POST /claims/{id}/challenge` |
| `backend/api/sources.py` | Create | `GET /sources/{id}` (claim_count via claim_sources) |
| `backend/api/query.py` | Rewrite | Canonical-claims-only hybrid search + synthesis |
| `backend/main.py` | Modify | Wire claims/sources/query/webhooks routers; remove papers |
| `backend/agents/base.py` | Modify | `run(self, **kwargs)` abstractmethod (drop `paper_id`) |
| `backend/agents/claim_stance.py` | Create | `ClaimStanceAgent` — 4-way verdict |
| `backend/worker.py` | Rewrite | Poll loop, `resolve` job type, `SELECT FOR UPDATE SKIP LOCKED` |
| `backend/resolve.py` | Create | `resolve(claim_id)` runner — retrieval + stance + merge/node/edges |
| `backend/events.py` | Unchanged | Generic emit/register |
| `backend/tests/conftest.py` | Modify | Add `db_available` fixture |
| `backend/tests/test_init.py` | Rewrite | New schema assertions |
| `backend/tests/test_claims_graph.py` | Rewrite | Node/edge unit tests |
| `backend/tests/test_scoring.py` | Rewrite | Stub tests |
| `backend/tests/test_claim_stance.py` | Create | 4-way verdict tests |
| `backend/tests/test_api.py` | Rewrite | Claims + sources API tests |
| `backend/tests/test_resolve.py` | Create | resolve runner unit tests (mocked graphiti + agent) |
| `backend/tests/test_query.py` | Rewrite | Canonical-claims query tests |
| `backend/tests/test_events.py` | Modify | Claim event strings |
| `backend/tests/test_integration.py` | Create | Full lifecycle (both resolve branches) |

**Deleted (Task 13):** `backend/api/papers.py`, `backend/agents/peer_review.py`, `backend/agents/adversarial.py`, `backend/agents/claim_extractor.py`, `backend/extraction.py`, `backend/verification.py`, and their tests (`test_adversarial.py`, `test_peer_review.py`, `test_verification.py`, `test_claim_extractor.py`, `test_claims_api.py`, `test_webhooks_api.py`).

**Task → spec mapping:** T1 schema+init · T2 graph · T3 POST · T4 GET list/by-id · T5 challenge · T6 sources · T7 confidence stub · T8 stance agent · T9 worker+resolve · T10 events · T11 integration · T12 query · T13 delete papers · T14 milestone update.

---

## Chunk 1: Foundation — Schema + Graph Layer

### Task 1: PostgreSQL Schema (canonical claims) + idempotent init + reset

**Files:**
- Rewrite: `backend/db/init.py`
- Create: `scripts/db_reset.py`
- Modify: `pixi.toml`
- Modify: `backend/tests/conftest.py`
- Rewrite: `backend/tests/test_init.py`

- [ ] **Step 1: Add the `db_available` fixture to `backend/tests/conftest.py`** (salvaged from the old impl branch — lets schema tests skip cleanly when Postgres is down). Append:

```python
@pytest.fixture
async def db_available(db_setup):
    """Skip the test cleanly when PostgreSQL is unavailable."""
    if _db_error:
        pytest.skip(f"DB unavailable: {_db_error}")
```

- [ ] **Step 2: Write the failing tests** — replace `backend/tests/test_init.py`:

```python
from backend.db.postgres import get_pool


async def _columns(table: str) -> set[str]:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            (table,),
        )
        return {r[0] for r in await result.fetchall()}


async def test_sources_table(db_available):
    assert {"id", "url", "source_type", "title", "created_at"} <= await _columns("sources")


async def test_claims_table_is_canonical(db_available):
    cols = await _columns("claims")
    assert {"id", "text", "claim_type", "confidence", "tags",
            "status", "graphiti_node_uuid", "supersedes_id",
            "created_at", "updated_at"} <= cols
    # canonical claims no longer carry a single source_id FK
    assert "source_id" not in cols


async def test_claim_sources_table(db_available):
    assert {"id", "claim_id", "source_id", "submitted_text", "created_at"} <= await _columns("claim_sources")


async def test_claim_merges_table(db_available):
    assert {"id", "from_claim_id", "into_claim_id", "similarity_score",
            "verdict", "model", "created_at"} <= await _columns("claim_merges")


async def test_jobs_table(db_available):
    assert {"id", "claim_id", "job_type", "status", "description",
            "created_at", "updated_at"} <= await _columns("jobs")


async def test_api_keys_table(db_available):
    assert {"id", "key_hash", "agent_platform", "role"} <= await _columns("api_keys")


async def test_papers_table_absent(db_available):
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_name = 'papers'"
        )
        assert await result.fetchone() is None
```

- [ ] **Step 3: Run to confirm failure** — `pixi run pytest backend/tests/test_init.py -v`. Expected: failures (claim_sources/claim_merges tables missing; `papers` may still exist).

- [ ] **Step 4: Rewrite `backend/db/init.py`** — idempotent create, plus a reset for the hard cut:

```python
from backend.db.postgres import get_pool

_TABLES_FK_SAFE_DROP_ORDER = [
    "jobs", "claim_merges", "claim_sources", "claims",
    "paper_revisions", "papers",   # legacy
]


async def init_postgres():
    """Idempotent schema creation. Never drops — safe to run on every startup."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.set_autocommit(True)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS sources (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                url         TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL CHECK (source_type IN ('arxiv','doi','url','agent')),
                title       TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                text               TEXT NOT NULL,
                claim_type         TEXT NOT NULL CHECK (claim_type IN
                                       ('empirical','methodological','conceptual','boundary')),
                confidence         FLOAT NOT NULL DEFAULT 0.4,
                tags               TEXT[] NOT NULL DEFAULT '{preliminary}',
                status             TEXT NOT NULL DEFAULT 'pending'
                                       CHECK (status IN ('pending','resolved','merged')),
                graphiti_node_uuid TEXT,
                supersedes_id      UUID REFERENCES claims(id),  -- set for constitutional amendments;
                                                                -- non-NULL => skip equivalence merge, write SUPERSEDES
                created_at         TIMESTAMPTZ DEFAULT NOW(),
                updated_at         TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS claims_status_idx ON claims (status)")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claim_sources (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                claim_id       UUID NOT NULL REFERENCES claims(id),
                source_id      UUID NOT NULL REFERENCES sources(id),
                submitted_text TEXT NOT NULL,
                created_at     TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (claim_id, source_id)
            )
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS claim_sources_claim_id_idx ON claim_sources (claim_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS claim_sources_source_id_idx ON claim_sources (source_id)")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claim_merges (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                from_claim_id    UUID NOT NULL REFERENCES claims(id),
                into_claim_id    UUID NOT NULL REFERENCES claims(id),
                similarity_score FLOAT,
                verdict          TEXT,
                model            TEXT,
                created_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS claim_merges_into_idx ON claim_merges (into_claim_id)")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                claim_id    UUID NOT NULL REFERENCES claims(id),
                job_type    TEXT NOT NULL CHECK (job_type IN ('resolve')),
                status      TEXT NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending','running','completed','failed')),
                description TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW(),
                updated_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS jobs_claim_id_idx ON jobs (claim_id)")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'viewer'
                                   CHECK (role IN ('viewer','contributor','admin','owner')),
                expires_at     TIMESTAMPTZ,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)


async def reset_postgres():
    """Destructive hard-cut. Drops legacy + claim tables in FK-safe order. NOT run on boot."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.set_autocommit(True)
        for table in _TABLES_FK_SAFE_DROP_ORDER:
            await conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
```

`sources` and `api_keys` are intentionally preserved by `reset_postgres()`.

- [ ] **Step 5: Create `scripts/db_reset.py`:**

```python
"""One-shot hard cut: drop legacy/claim tables, recreate the canonical schema.
Run deliberately: `pixi run db-reset`. Never runs on app startup."""
import asyncio
from backend.db.postgres import init_pool, get_pool
from backend.db.init import reset_postgres, init_postgres


async def main():
    await init_pool()
    await reset_postgres()
    await init_postgres()
    pool = await get_pool()
    await pool.close()
    print("✓ database reset to canonical-claims schema")


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 6: Add the `db-reset` task to `pixi.toml`** under `[tasks]`:

```toml
db-reset = "PYTHONPATH=. python scripts/db_reset.py"
```

- [ ] **Step 7: Run tests** — `pixi run pytest backend/tests/test_init.py -v`. Expected: 7 PASS (or skipped if no DB). If `papers` still exists from a prior schema, run `pixi run db-reset` once, then re-run.

- [ ] **Step 8: Commit**

```bash
git add backend/db/init.py scripts/db_reset.py pixi.toml backend/tests/conftest.py backend/tests/test_init.py
git commit -m "feat(M1): canonical-claims schema — claims+claim_sources+claim_merges, idempotent init, db-reset"
```

---

### Task 2: Graphiti Claim Node Layer (direct node, no self-edge)

**Files:**
- Rewrite: `backend/db/claims_graph.py`
- Rewrite: `backend/tests/test_claims_graph.py`

- [ ] **Step 1: Write the failing tests** — replace `backend/tests/test_claims_graph.py`:

```python
from unittest.mock import AsyncMock, MagicMock
from backend.db.claims_graph import add_claim_node, add_stance_edge, STANCE_TO_RELATION


def test_stance_to_relation_map():
    assert STANCE_TO_RELATION["supports"] == "SUPPORTS"
    assert STANCE_TO_RELATION["contradicts"] == "CONTRADICTS"
    assert STANCE_TO_RELATION["supersedes"] == "SUPERSEDES"
    # equivalence is a merge, not an edge; QUALIFIES is dropped
    assert "equivalent" not in STANCE_TO_RELATION
    assert "qualifies" not in STANCE_TO_RELATION
    for v in STANCE_TO_RELATION.values():
        assert v == v.upper()


def _mock_graphiti():
    g = MagicMock()
    g.embedder = MagicMock()
    g.driver = MagicMock()
    return g


async def test_add_claim_node_saves_node_with_embedding(monkeypatch):
    g = _mock_graphiti()
    saved = {}

    async def fake_gen(self, embedder):
        saved["embedded"] = True

    async def fake_save(self, driver):
        saved["uuid"] = str(self.uuid)
        saved["labels"] = self.labels
        saved["attrs"] = self.attributes

    monkeypatch.setattr("backend.db.claims_graph.EntityNode.generate_name_embedding", fake_gen)
    monkeypatch.setattr("backend.db.claims_graph.EntityNode.save", fake_save)

    uuid = await add_claim_node(
        graphiti=g, claim_text="Self-attention scales quadratically",
        claim_type="empirical", claim_id="claim-1", confidence=0.3,
    )
    assert uuid == saved["uuid"]
    assert saved["embedded"] is True
    assert "Claim" in saved["labels"] and "empirical" in saved["labels"]
    assert saved["attrs"]["claim_id"] == "claim-1"


async def test_add_claim_node_returns_none_on_failure(monkeypatch):
    g = _mock_graphiti()

    async def boom(self, embedder):
        raise RuntimeError("embed down")

    monkeypatch.setattr("backend.db.claims_graph.EntityNode.generate_name_embedding", boom)
    uuid = await add_claim_node(
        graphiti=g, claim_text="x", claim_type="empirical", claim_id="c", confidence=0.3,
    )
    assert uuid is None


async def test_add_stance_edge_contradicts(monkeypatch):
    g = _mock_graphiti()
    captured = {}

    async def fake_save(self, driver):
        captured["name"] = self.name
        captured["src"] = self.source_node_uuid
        captured["tgt"] = self.target_node_uuid

    monkeypatch.setattr("backend.db.claims_graph.EntityEdge.save", fake_save)
    ok = await add_stance_edge(g, "uuid-a", "uuid-b", "contradicts")
    assert ok is True
    assert captured["name"] == "CONTRADICTS"
    assert captured["src"] == "uuid-a" and captured["tgt"] == "uuid-b"
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_claims_graph.py -v`. Expected: ImportError.

- [ ] **Step 3: Rewrite `backend/db/claims_graph.py`:**

```python
import logging
from datetime import datetime, timezone

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

# Equivalence is handled by MERGING (no edge). QUALIFIES is intentionally absent.
STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "supersedes": "SUPERSEDES",
    "cites": "CITES",
}

GROUP_ID = "claims"


async def add_claim_node(graphiti, claim_text, claim_type, claim_id, confidence) -> str | None:
    """Create ONE canonical claim node. No add_triplet / no embedding dedup — identity is
    resolved by the worker before this is ever called. Returns node UUID or None."""
    now = datetime.now(timezone.utc)
    node = EntityNode(
        name=claim_text,
        labels=["Claim", claim_type],
        summary=claim_text,
        attributes={"claim_id": str(claim_id), "claim_type": claim_type, "confidence": confidence},
        group_id=GROUP_ID,
        created_at=now,
    )
    try:
        await node.generate_name_embedding(graphiti.embedder)
        await node.save(graphiti.driver)
        return str(node.uuid)
    except Exception as e:
        logger.error("add_claim_node failed for claim %s: %s", claim_id, e)
        return None


async def add_stance_edge(graphiti, source_claim_uuid, target_claim_uuid, stance) -> bool:
    """Directed edge between two existing claim NODES. `stance` in {supports, contradicts, supersedes}."""
    relation = STANCE_TO_RELATION.get(stance)
    if relation is None:
        logger.warning("No edge relation for stance %r — skipping", stance)
        return False
    now = datetime.now(timezone.utc)
    edge = EntityEdge(
        name=relation,
        fact=f"{source_claim_uuid} {relation.lower()} {target_claim_uuid}",
        source_node_uuid=source_claim_uuid,
        target_node_uuid=target_claim_uuid,
        group_id=GROUP_ID,
        created_at=now,
        attributes={"stance": stance},
    )
    try:
        await edge.save(graphiti.driver)
        return True
    except Exception as e:
        logger.error("add_stance_edge %s %s→%s failed: %s", relation, source_claim_uuid, target_claim_uuid, e)
        return False
```

- [ ] **Step 4: Run tests** — `pixi run pytest backend/tests/test_claims_graph.py -v`. Expected: 5 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/db/claims_graph.py backend/tests/test_claims_graph.py
git commit -m "feat(M1): claims-native Graphiti layer — direct node save, stance edges, no self-edge dedup"
```

---

## Chunk 2: Claims API + Sources

These tasks need a live PostgreSQL (`docker compose up -d`). Tests use `httpx.AsyncClient` against the ASGI app and will skip Graphiti work (node creation happens in the worker, not in `POST`).

### Task 3: `POST /claims`

**Files:**
- Rewrite: `backend/constants.py` (add limits + thresholds)
- Rewrite: `backend/api/claims.py` (POST only this task; GET/challenge added in Tasks 4–5)
- Modify: `backend/main.py`
- Rewrite: `backend/tests/test_api.py` (POST tests this task)

- [ ] **Step 1: Update `backend/constants.py`** — ensure these exist (keep any unrelated existing constants):

```python
VERIFIED_THRESHOLD = 0.85          # tag threshold (documented; scoring stubbed in M1)
DISPUTED_THRESHOLD = 0.30
STANCE_SIMILARITY_THRESHOLD = 0.75  # retrieval gate for the resolve worker
CLAIMS_DEFAULT_LIMIT = 20
QUERY_DEFAULT_LIMIT = 10
```

- [ ] **Step 2: Write the failing tests** — replace `backend/tests/test_api.py`:

```python
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app

BASE = {
    "text": "Self-attention scales quadratically with sequence length",
    "source_url": "https://arxiv.org/abs/1706.03762",
    "source_type": "arxiv",
    "claim_type": "empirical",
}


def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_health():
    async with client() as c:
        assert (await c.get("/health")).status_code == 200


async def test_submit_returns_201_pending():
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t3-201"})
    assert r.status_code == 201
    d = r.json()
    assert d["text"] == BASE["text"]
    assert d["claim_type"] == "empirical"
    assert d["confidence"] == pytest.approx(0.3, abs=0.01)
    assert d["status"] == "pending"
    assert "preliminary" in d["tags"]
    assert d["source_count"] == 1


async def test_submit_creates_source_and_claim_source():
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t3-src"})
    assert r.status_code == 201
    assert r.json()["source_count"] == 1


async def test_submit_deduplicates_source():
    url = "https://arxiv.org/abs/t3-dedup"
    async with client() as c:
        r1 = await c.post("/claims", json={**BASE, "source_url": url, "text": "Claim A t3"})
        r2 = await c.post("/claims", json={**BASE, "source_url": url, "text": "Claim B t3"})
    # different claims, same source row reused (verified via GET /sources in Task 6)
    assert r1.status_code == 201 and r2.status_code == 201


async def test_submit_constitutional_tag():
    async with client() as c:
        r = await c.post("/claims", json={
            "text": "Hospital may birth at most 5 concurrent agents",
            "source_url": "agent://admin", "source_type": "agent",
            "claim_type": "conceptual", "constitutional": True,
        })
    assert r.status_code == 201
    assert "constitutional" in r.json()["tags"]


async def test_submit_invalid_claim_type_422():
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "claim_type": "bogus"})
    assert r.status_code == 422


async def test_submit_invalid_source_type_422():
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "source_type": "bogus"})
    assert r.status_code == 422


async def test_submit_missing_source_url_422():
    async with client() as c:
        r = await c.post("/claims", json={"text": "x", "claim_type": "empirical"})
    assert r.status_code == 422
```

- [ ] **Step 3: Run to confirm failure** — `pixi run pytest backend/tests/test_api.py -v`. Expected: failures (no claims POST in new shape yet).

- [ ] **Step 4: Rewrite `backend/api/claims.py`** (POST + shared helpers; GET/challenge appended in Tasks 4–5):

```python
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/claims", tags=["claims"])

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_SOURCE_TYPES = {"arxiv", "doi", "url", "agent"}

# Shared SELECT — canonical claim row + live source_count.
_CLAIM_SELECT = """
    SELECT c.id, c.text, c.claim_type, c.confidence, c.tags, c.status,
           c.graphiti_node_uuid, c.supersedes_id, c.created_at, c.updated_at,
           (SELECT COUNT(*) FROM claim_sources cs WHERE cs.claim_id = c.id) AS source_count
    FROM claims c
"""


class ClaimSubmission(BaseModel):
    text: str
    source_url: str
    source_type: str = "url"
    source_title: Optional[str] = None
    claim_type: str
    constitutional: bool = False
    supersedes_id: Optional[str] = None


class ClaimResponse(BaseModel):
    id: str
    text: str
    claim_type: str
    confidence: float
    tags: list[str]
    status: str
    graphiti_node_uuid: Optional[str]
    supersedes_id: Optional[str]
    source_count: int
    created_at: str
    updated_at: str


def _row_to_claim(row) -> ClaimResponse:
    return ClaimResponse(
        id=str(row[0]), text=row[1], claim_type=row[2], confidence=row[3],
        tags=list(row[4]) if row[4] else [], status=row[5],
        graphiti_node_uuid=row[6], supersedes_id=str(row[7]) if row[7] else None,
        source_count=int(row[10]), created_at=row[8].isoformat(), updated_at=row[9].isoformat(),
    )


async def _get_or_create_source(conn, url, source_type, title) -> str:
    result = await conn.execute(
        """
        INSERT INTO sources (url, source_type, title) VALUES (%s, %s, %s)
        ON CONFLICT (url) DO UPDATE SET source_type = EXCLUDED.source_type
        RETURNING id
        """,
        (url, source_type, title),
    )
    return str((await result.fetchone())[0])


@router.post("", status_code=201, response_model=ClaimResponse)
async def submit_claim(claim: ClaimSubmission):
    # TODO: auth — contributor role required; admin required when constitutional (M3)
    if claim.claim_type not in _VALID_TYPES:
        raise HTTPException(422, f"claim_type must be one of {sorted(_VALID_TYPES)}")
    if claim.source_type not in _VALID_SOURCE_TYPES:
        raise HTTPException(422, f"source_type must be one of {sorted(_VALID_SOURCE_TYPES)}")

    confidence = get_initial_confidence_for_claim(claim.claim_type)
    tags = ["preliminary"] + (["constitutional"] if claim.constitutional else [])

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            source_id = await _get_or_create_source(
                conn, claim.source_url, claim.source_type, claim.source_title
            )
            result = await conn.execute(
                """
                INSERT INTO claims (text, claim_type, confidence, tags, supersedes_id)
                VALUES (%s, %s, %s, %s, %s) RETURNING id
                """,
                (claim.text, claim.claim_type, confidence, tags, claim.supersedes_id),
            )
            claim_id = str((await result.fetchone())[0])
            await conn.execute(
                "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s, %s, %s)",
                (claim_id, source_id, claim.text),
            )
            await conn.execute(
                "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s)",
                (claim_id, f"resolve new claim: {claim.text[:80]}"),
            )
            await conn.commit()

            result = await conn.execute(_CLAIM_SELECT + " WHERE c.id = %s", (claim_id,))
            row = await result.fetchone()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("submit_claim failed: %s", e)
        raise HTTPException(500, "Failed to store claim")

    try:
        from backend.events import emit
        await emit("claim.created", {"claim_id": claim_id, "source_id": source_id})
    except Exception:
        pass

    return _row_to_claim(row)
```

- [ ] **Step 5: Update `backend/main.py`** — wire the claims router and remove papers:

```python
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

from backend.db.graphiti_client import init_graphiti, close_graphiti  # noqa: E402
from backend.db.postgres import init_pool, get_pool  # noqa: E402
from backend.db.init import init_postgres  # noqa: E402
from backend.worker import start_worker, stop_worker  # noqa: E402
from backend.api.claims import router as claims_router  # noqa: E402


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


@app.get("/health")
async def health():
    return {"status": "ok"}
```

Note: `sources_router`, `query_router`, `webhooks_router` are added in Tasks 6, 12, and (webhooks) here if it already exists — re-add `from backend.api.webhooks import router as webhooks_router` + `app.include_router(webhooks_router)` if `backend/api/webhooks.py` is present and not slated for deletion.

- [ ] **Step 6: Run tests** — `pixi run pytest backend/tests/test_api.py -v`. Expected: all POST tests PASS (skip if no DB).

- [ ] **Step 7: Commit**

```bash
git add backend/constants.py backend/api/claims.py backend/main.py backend/tests/test_api.py
git commit -m "feat(M1): POST /claims — pending canonical claim + claim_sources + resolve job"
```

---

### Task 4: `GET /claims` and `GET /claims/{id}`

**Files:**
- Modify: `backend/api/claims.py` (append list + get-by-id)
- Modify: `backend/tests/test_api.py` (append tests)

- [ ] **Step 1: Append failing tests** to `backend/tests/test_api.py`:

```python
async def test_list_returns_items_total():
    async with client() as c:
        r = await c.get("/claims")
    assert r.status_code == 200
    d = r.json()
    assert "items" in d and "total" in d


async def test_list_excludes_merged_by_default():
    async with client() as c:
        r = await c.get("/claims")
    assert all(item["status"] != "merged" for item in r.json()["items"])


async def test_list_filter_claim_type():
    async with client() as c:
        r = await c.get("/claims?claim_type=empirical")
    assert r.status_code == 200
    assert all(i["claim_type"] == "empirical" for i in r.json()["items"])


async def test_get_by_id_includes_sources():
    async with client() as c:
        created = await c.post("/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t4-byid",
                                                "text": "Unique t4 by-id claim"})
        cid = created.json()["id"]
        r = await c.get(f"/claims/{cid}")
    assert r.status_code == 200
    d = r.json()
    assert d["id"] == cid
    assert isinstance(d["sources"], list) and len(d["sources"]) == 1
    assert d["sources"][0]["source_type"] == "arxiv"
    assert isinstance(d["merged_from"], list)


async def test_get_by_id_404():
    async with client() as c:
        r = await c.get("/claims/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


async def test_delete_not_allowed_405():
    async with client() as c:
        r = await c.delete("/claims/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 405
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_api.py -k "list or by_id or delete" -v`. Expected: failures / 404 on missing routes.

- [ ] **Step 3: Append to `backend/api/claims.py`** (after `submit_claim`):

```python
from fastapi import Query


class ClaimListResponse(BaseModel):
    items: list[ClaimResponse]
    total: int
    limit: int
    offset: int


class SourceRef(BaseModel):
    source_id: str
    url: str
    source_type: str
    submitted_text: str


class ClaimDetail(ClaimResponse):
    sources: list[SourceRef] = []
    merged_from: list[str] = []


class MergedTombstone(BaseModel):
    id: str
    status: str
    merged_into: str
    text: str
    confidence: float
    tags: list[str]


@router.get("", response_model=ClaimListResponse)
async def list_claims(
    claim_type: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    source_id: Optional[str] = Query(None),
    source_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    min_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    from backend.constants import CLAIMS_DEFAULT_LIMIT  # noqa: F401
    filters, params = [], []
    if status:
        filters.append("c.status = %s"); params.append(status)
    else:
        filters.append("c.status IN ('pending','resolved')")  # hide merged tombstones
    if claim_type:
        filters.append("c.claim_type = %s"); params.append(claim_type)
    if tag:
        filters.append("%s = ANY(c.tags)"); params.append(tag)
    if min_confidence is not None:
        filters.append("c.confidence >= %s"); params.append(min_confidence)
    if max_confidence is not None:
        filters.append("c.confidence <= %s"); params.append(max_confidence)
    # source filters require EXISTS against claim_sources (and sources for type)
    if source_id:
        filters.append("EXISTS (SELECT 1 FROM claim_sources cs WHERE cs.claim_id = c.id AND cs.source_id = %s)")
        params.append(source_id)
    if source_type:
        filters.append(
            "EXISTS (SELECT 1 FROM claim_sources cs JOIN sources s ON s.id = cs.source_id "
            "WHERE cs.claim_id = c.id AND s.source_type = %s)"
        )
        params.append(source_type)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            cnt = await conn.execute(f"SELECT COUNT(*) FROM claims c {where}", params)
            total = (await cnt.fetchone())[0]
            rows = await conn.execute(
                _CLAIM_SELECT + f" {where} ORDER BY c.confidence DESC, c.created_at DESC LIMIT %s OFFSET %s",
                params + [limit, offset],
            )
            items = [_row_to_claim(r) for r in await rows.fetchall()]
    except Exception as e:
        logger.error("list_claims failed: %s", e)
        raise HTTPException(500, "Failed to fetch claims")
    return ClaimListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{claim_id}")
async def get_claim(claim_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(_CLAIM_SELECT + " WHERE c.id = %s", (claim_id,))
            row = await result.fetchone()
            if row is None:
                raise HTTPException(404, "Claim not found")

            if row[5] == "merged":
                m = await conn.execute(
                    "SELECT into_claim_id FROM claim_merges WHERE from_claim_id = %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (claim_id,),
                )
                into = (await m.fetchone())
                return MergedTombstone(
                    id=str(row[0]), status="merged",
                    merged_into=str(into[0]) if into else "",
                    text=row[1], confidence=row[3], tags=list(row[4]) if row[4] else [],
                )

            srcs = await conn.execute(
                """
                SELECT cs.source_id, s.url, s.source_type, cs.submitted_text
                FROM claim_sources cs JOIN sources s ON s.id = cs.source_id
                WHERE cs.claim_id = %s ORDER BY cs.created_at
                """,
                (claim_id,),
            )
            sources = [
                SourceRef(source_id=str(s[0]), url=s[1], source_type=s[2], submitted_text=s[3])
                for s in await srcs.fetchall()
            ]
            mf = await conn.execute(
                "SELECT from_claim_id FROM claim_merges WHERE into_claim_id = %s", (claim_id,)
            )
            merged_from = [str(r[0]) for r in await mf.fetchall()]
    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_claim %s failed: %s", claim_id, e)
        raise HTTPException(500, "Failed to fetch claim")

    base = _row_to_claim(row).model_dump()
    return ClaimDetail(**base, sources=sources, merged_from=merged_from)
```

- [ ] **Step 4: Run tests** — `pixi run pytest backend/tests/test_api.py -v`. Expected: all PASS. (`test_delete_not_allowed_405` returns 405 because `GET /claims/{id}` registers the path but not DELETE.)

- [ ] **Step 5: Commit**

```bash
git add backend/api/claims.py backend/tests/test_api.py
git commit -m "feat(M1): GET /claims (merged hidden) + GET /claims/{id} (sources, merged tombstone)"
```

---

### Task 5: `POST /claims/{id}/challenge`

**Files:**
- Modify: `backend/api/claims.py` (append)
- Modify: `backend/tests/test_api.py` (append)

- [ ] **Step 1: Append failing tests:**

```python
async def test_challenge_returns_job_id():
    async with client() as c:
        created = await c.post("/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t5-ch",
                                                "text": "Unique t5 challenge claim"})
        cid = created.json()["id"]
        r = await c.post(f"/claims/{cid}/challenge")
    assert r.status_code == 200
    assert "job_id" in r.json()
    assert r.json()["claim_id"] == cid


async def test_challenge_404():
    async with client() as c:
        r = await c.post("/claims/00000000-0000-0000-0000-000000000000/challenge")
    assert r.status_code == 404
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_api.py -k challenge -v`.

- [ ] **Step 3: Append to `backend/api/claims.py`:**

```python
class ChallengeResponse(BaseModel):
    job_id: str
    claim_id: str       # canonical id actually re-enqueued
    requested_id: str   # the id the caller passed


@router.post("/{claim_id}/challenge", response_model=ChallengeResponse)
async def challenge_claim(claim_id: str):
    # TODO: auth — contributor role required
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (await conn.execute(
                "SELECT status FROM claims WHERE id = %s", (claim_id,)
            )).fetchone()
            if row is None:
                raise HTTPException(404, "Claim not found")

            target = claim_id
            if row[0] == "merged":  # follow merged_into to the live canonical
                m = await (await conn.execute(
                    "SELECT into_claim_id FROM claim_merges WHERE from_claim_id = %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (claim_id,),
                )).fetchone()
                if m:
                    target = str(m[0])

            job = await (await conn.execute(
                "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s) RETURNING id",
                (target, f"challenge re-resolve for {target}"),
            )).fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("challenge_claim %s failed: %s", claim_id, e)
        raise HTTPException(500, "Failed to enqueue challenge")

    try:
        from backend.events import emit
        await emit("claim.challenged", {"claim_id": str(target), "requested_id": claim_id,
                                        "job_id": str(job[0])})
    except Exception:
        pass
    return ChallengeResponse(job_id=str(job[0]), claim_id=str(target), requested_id=claim_id)
```

- [ ] **Step 4: Run tests** — `pixi run pytest backend/tests/test_api.py -k challenge -v`. Expected: 2 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/api/claims.py backend/tests/test_api.py
git commit -m "feat(M1): POST /claims/{id}/challenge — re-enqueue resolve, follow merged_into"
```

---

### Task 6: `GET /sources/{id}`

**Files:**
- Create: `backend/api/sources.py`
- Modify: `backend/main.py`
- Modify: `backend/tests/test_api.py` (append)

- [ ] **Step 1: Append failing tests:**

```python
async def test_get_source_with_claim_count():
    url = "https://arxiv.org/abs/t6-src"
    async with client() as c:
        created = await c.post("/claims", json={**BASE, "source_url": url,
                                                "source_title": "Attention Is All You Need",
                                                "text": "Unique t6 source claim"})
        sid = created.json()  # need source_id — fetch via detail
        cid = sid["id"]
        detail = await c.get(f"/claims/{cid}")
        source_id = detail.json()["sources"][0]["source_id"]
        r = await c.get(f"/sources/{source_id}")
    assert r.status_code == 200
    d = r.json()
    assert d["id"] == source_id
    assert d["claim_count"] >= 1


async def test_get_source_404():
    async with client() as c:
        r = await c.get("/sources/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_api.py -k source -v`. Expected: 404 (router not registered).

- [ ] **Step 3: Create `backend/api/sources.py`:**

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
            row = await (await conn.execute(
                """
                SELECT s.id, s.url, s.source_type, s.title, s.created_at,
                       (SELECT COUNT(*) FROM claim_sources cs WHERE cs.source_id = s.id) AS claim_count
                FROM sources s WHERE s.id = %s
                """,
                (source_id,),
            )).fetchone()
    except Exception as e:
        logger.error("get_source %s failed: %s", source_id, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return SourceResponse(
        id=str(row[0]), url=row[1], source_type=row[2], title=row[3],
        created_at=row[4].isoformat(), claim_count=int(row[5]),
    )
```

- [ ] **Step 4: Register the router in `backend/main.py`** — add import and `app.include_router(sources_router)`:

```python
from backend.api.sources import router as sources_router  # noqa: E402
# ...
app.include_router(sources_router)
```

- [ ] **Step 5: Run tests** — `pixi run pytest backend/tests/test_api.py -k source -v`. Expected: 2 PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/api/sources.py backend/main.py backend/tests/test_api.py
git commit -m "feat(M1): GET /sources/{id} — claim_count via claim_sources"
```

---

## Chunk 3: Resolution Engine — Confidence Stub, Stance Agent, Worker

### Task 7: Confidence Scoring Stubs

**Files:**
- Rewrite: `backend/scoring/confidence.py`
- Rewrite: `backend/tests/test_scoring.py`

- [ ] **Step 1: Write the failing tests** — replace `backend/tests/test_scoring.py`:

```python
import asyncio
import pytest
from backend.scoring.confidence import get_initial_confidence_for_claim, update_claim_confidence


@pytest.mark.parametrize("ctype,expected", [
    ("empirical", 0.3), ("methodological", 0.4), ("conceptual", 0.5),
    ("boundary", 0.4), ("unknown", 0.4),
])
def test_initial_confidence(ctype, expected):
    assert get_initial_confidence_for_claim(ctype) == pytest.approx(expected)


def test_update_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        asyncio.run(update_claim_confidence("claim-id", "supports", 1.0, "source-id"))
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_scoring.py -v`.

- [ ] **Step 3: Rewrite `backend/scoring/confidence.py`:**

```python
def get_initial_confidence_for_claim(claim_type: str) -> float:
    """Initial confidence by claim type. Empirical starts lower (needs evidence).
    TODO (beta): calibrate from real data; factor in api_keys.role trust tier."""
    return {"empirical": 0.3, "methodological": 0.4, "conceptual": 0.5, "boundary": 0.4}.get(
        claim_type, 0.4
    )


async def update_claim_confidence(claim_id: str, stance: str, weight: float, source_id: str) -> float:
    """Apply a stance verdict to a claim's confidence.

    Tag thresholds (reference): verified >= 0.85, preliminary 0.31-0.84, disputed <= 0.30.
    TODO (beta): source-diversity weighted model.
      - more independent sources -> higher confidence (corroboration)
      - same source again -> 0.5x weight (no self-corroboration)
      - aggregate: clamp((supports_w - contradicts_w + 1.0) / 2.0, 0, 1)
    The M1 merge path does NOT call this (it would crash) — reweighting hooks in here at beta.
    """
    raise NotImplementedError(
        "Confidence scoring not implemented — scheduled for beta. "
        "See docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md"
    )
```

- [ ] **Step 4: Run tests** — `pixi run pytest backend/tests/test_scoring.py -v`. Expected: 6 PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/scoring/confidence.py backend/tests/test_scoring.py
git commit -m "feat(M1): confidence stubs — per-type initial, update_claim_confidence raises NotImplementedError"
```

---

### Task 8: `ClaimStanceAgent` — 4-way verdict

**Files:**
- Modify: `backend/agents/base.py` (abstractmethod signature)
- Create: `backend/agents/claim_stance.py`
- Create: `backend/tests/test_claim_stance.py`

- [ ] **Step 1: Write the failing tests** — create `backend/tests/test_claim_stance.py`:

```python
import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.claim_stance import ClaimStanceAgent


@pytest.fixture
def agent():
    return ClaimStanceAgent()


@pytest.mark.parametrize("verdict", ["equivalent", "supports", "contradicts", "unrelated"])
async def test_returns_valid_verdict(agent, verdict):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={"stance": verdict})):
        assert await agent.run(claim_a="A", claim_b="B") == verdict


async def test_invalid_verdict_defaults_unrelated(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={"stance": "maybe"})):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"


async def test_malformed_response_defaults_unrelated(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"


async def test_llm_error_defaults_unrelated(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(side_effect=RuntimeError("down"))):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_claim_stance.py -v`. Expected: ImportError.

- [ ] **Step 3: Change the abstractmethod in `backend/agents/base.py`** — replace:

```python
    @abstractmethod
    async def run(self, paper_id: str, **kwargs) -> dict:
        pass
```

with:

```python
    @abstractmethod
    async def run(self, **kwargs) -> dict:
        pass
```

- [ ] **Step 4: Create `backend/agents/claim_stance.py`:**

```python
import logging
from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_VALID = {"equivalent", "supports", "contradicts", "unrelated"}

_SYSTEM_PROMPT = """\
You assess the logical relationship between two scientific claims, A and B.

Return JSON with one field "stance", one of:
- "equivalent": A and B assert the same thing (same quantity, same direction, same scope).
  Be strict — "improves X by 5%" and "improves X by 50%" are NOT equivalent.
- "supports": distinct claims that corroborate or agree.
- "contradicts": claims that make opposing assertions about the same thing.
- "unrelated": different topics.

Respond with valid JSON only, no prose, no markdown:
{"stance": "equivalent|supports|contradicts|unrelated"}
"""


class ClaimStanceAgent(BaseAgent):
    async def run(self, **kwargs) -> str:
        """Return one of equivalent|supports|contradicts|unrelated. Defaults to 'unrelated' on any failure."""
        claim_a = kwargs.get("claim_a", "")
        claim_b = kwargs.get("claim_b", "")
        try:
            result = await self._call_llm_json(_SYSTEM_PROMPT, f'Claim A: "{claim_a}"\nClaim B: "{claim_b}"')
            stance = result.get("stance", "unrelated")
            if stance not in _VALID:
                logger.warning("Invalid stance %r — defaulting to unrelated", stance)
                return "unrelated"
            return stance
        except Exception as e:
            logger.error("ClaimStanceAgent failed: %s", e)
            return "unrelated"
```

- [ ] **Step 5: Run tests** — `pixi run pytest backend/tests/test_claim_stance.py -v`. Expected: 7 PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/base.py backend/agents/claim_stance.py backend/tests/test_claim_stance.py
git commit -m "feat(M1): ClaimStanceAgent — 4-way verdict (equivalent/supports/contradicts/unrelated)"
```

---

### Task 9: Worker + `resolve` Runner

**Files:**
- Modify: `backend/config.py` (worker settings)
- Rewrite: `backend/worker.py`
- Create: `backend/resolve.py`
- Create: `backend/tests/test_resolve.py`

- [ ] **Step 1: Update `backend/config.py`** — replace the four paper-worker settings (`verification_workers`, `verification_poll_interval`, `claim_dedup_threshold`, `extraction_job_delay`) with:

```python
    # Background worker
    worker_concurrency: int = 2
    worker_poll_interval: int = 10   # seconds between queue polls
    resolve_job_delay: float = 2.0   # seconds between resolve jobs (rate-limit LLM)
    resolve_top_k: int = 10          # candidate nodes retrieved per resolve
```

- [ ] **Step 2: Write the failing tests** — create `backend/tests/test_resolve.py`:

```python
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from backend.db.postgres import get_pool


async def _mk_source(conn, url):
    r = await conn.execute("INSERT INTO sources (url, source_type) VALUES (%s,'url') RETURNING id", (url,))
    return str((await r.fetchone())[0])


async def _mk_claim(conn, source_id, text, status="pending", node_uuid=None):
    r = await conn.execute(
        "INSERT INTO claims (text, claim_type, confidence, status, graphiti_node_uuid) "
        "VALUES (%s,'conceptual',0.5,%s,%s) RETURNING id",
        (text, status, node_uuid),
    )
    cid = str((await r.fetchone())[0])
    await conn.execute(
        "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s,%s,%s)",
        (cid, source_id, text),
    )
    await conn.commit()
    return cid


def _node(claim_id, uuid, name):
    return SimpleNamespace(attributes={"claim_id": claim_id}, uuid=uuid, name=name)


def _fake_graphiti(nodes):
    g = SimpleNamespace()
    g.search_ = AsyncMock(return_value=SimpleNamespace(nodes=nodes, edges=[], episodes=[]))
    return g


async def test_resolve_equivalent_merges(db_available):
    from backend.resolve import run_resolve
    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-eq-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-eq-new")
        canon = await _mk_claim(conn, s1, "Attention is O(n^2)", status="resolved", node_uuid="node-canon")
        pending = await _mk_claim(conn, s2, "Self-attention scales quadratically")

    g = _fake_graphiti([_node(canon, "node-canon", "Attention is O(n^2)")])
    with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)), \
         patch("backend.resolve.ClaimStanceAgent.run", new=AsyncMock(return_value="equivalent")):
        await run_resolve(pending)

    async with pool.connection() as conn:
        st = await (await conn.execute("SELECT status FROM claims WHERE id=%s", (pending,))).fetchone()
        mg = await (await conn.execute(
            "SELECT into_claim_id FROM claim_merges WHERE from_claim_id=%s", (pending,))).fetchone()
    assert st[0] == "merged"
    assert mg is not None and str(mg[0]) == canon


async def test_resolve_no_candidates_creates_node(db_available):
    from backend.resolve import run_resolve
    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-nocand")
        cid = await _mk_claim(conn, s, "A wholly novel claim about widgets")

    g = _fake_graphiti([])
    with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)), \
         patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")):
        await run_resolve(cid)

    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT status, graphiti_node_uuid FROM claims WHERE id=%s", (cid,))).fetchone()
    assert row[0] == "resolved" and row[1] == "node-new"


async def test_resolve_contradicts_tags_conflicting(db_available):
    from backend.resolve import run_resolve
    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-con-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-con-new")
        canon = await _mk_claim(conn, s1, "Transformers generalize compositionally",
                                status="resolved", node_uuid="node-c")
        pending = await _mk_claim(conn, s2, "Transformers do not generalize compositionally")

    g = _fake_graphiti([_node(canon, "node-c", "Transformers generalize compositionally")])
    edge = AsyncMock(return_value=True)
    with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)), \
         patch("backend.resolve.ClaimStanceAgent.run", new=AsyncMock(return_value="contradicts")), \
         patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")), \
         patch("backend.resolve.add_stance_edge", new=edge):
        await run_resolve(pending)

    async with pool.connection() as conn:
        new_tags = (await (await conn.execute("SELECT tags FROM claims WHERE id=%s", (pending,))).fetchone())[0]
        canon_tags = (await (await conn.execute("SELECT tags FROM claims WHERE id=%s", (canon,))).fetchone())[0]
    assert "conflicting" in new_tags and "conflicting" in canon_tags
    assert edge.await_args.kwargs.get("stance") == "contradicts" or "contradicts" in edge.await_args.args


async def test_resolve_graphiti_unavailable_is_noop(db_available):
    from backend.resolve import run_resolve
    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-nograph")
        cid = await _mk_claim(conn, s, "Claim with no graph backend")

    with patch("backend.resolve.get_graphiti", new=AsyncMock(side_effect=Exception("unavailable"))):
        await run_resolve(cid)  # must not raise

    async with pool.connection() as conn:
        st = (await (await conn.execute("SELECT status FROM claims WHERE id=%s", (cid,))).fetchone())[0]
    assert st == "pending"  # left for retry/challenge
```

- [ ] **Step 3: Run to confirm failure** — `pixi run pytest backend/tests/test_resolve.py -v`. Expected: ImportError.

- [ ] **Step 4: Create `backend/resolve.py`:**

```python
"""resolve(claim_id): identity resolution + edge inference for one claim.

1. retrieve similar canonical claim NODES (threshold-gated).
2. 4-way stance per candidate via ClaimStanceAgent.
3. equivalent (pending claim only, non-amendment) -> merge into canonical (tombstone).
4. else -> create node + write SUPPORTS/CONTRADICTS edges, tag [conflicting] on contradictions.
"""
import copy
import logging

from graphiti_core.search.search_config_recipes import NODE_HYBRID_SEARCH_RRF

from backend.agents.claim_stance import ClaimStanceAgent
from backend.config import settings
from backend.constants import STANCE_SIMILARITY_THRESHOLD
from backend.db.claims_graph import add_claim_node, add_stance_edge
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)


def _node_search_config(top_k: int):
    cfg = copy.deepcopy(NODE_HYBRID_SEARCH_RRF)
    cfg.limit = top_k
    node_cfg = getattr(cfg, "node_config", None)
    if node_cfg is not None and hasattr(node_cfg, "sim_min_score"):
        node_cfg.sim_min_score = STANCE_SIMILARITY_THRESHOLD
    return cfg


async def _emit(event, payload):
    try:
        from backend.events import emit
        await emit(event, payload)
    except Exception:
        pass


async def run_resolve(claim_id: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT text, claim_type, confidence, status, graphiti_node_uuid, supersedes_id "
            "FROM claims WHERE id=%s", (claim_id,))).fetchone()
        if row is None:
            logger.error("resolve: claim %s not found", claim_id)
            return
        text, claim_type, confidence, status, node_uuid, supersedes_id = row
        src = await (await conn.execute(
            "SELECT source_id FROM claim_sources WHERE claim_id=%s ORDER BY created_at LIMIT 1",
            (claim_id,))).fetchone()
        source_id = str(src[0]) if src else None

    is_first = status == "pending"

    # 1. retrieve candidate nodes
    try:
        graphiti = await get_graphiti()
        results = await graphiti.search_(
            query=text, config=_node_search_config(settings.resolve_top_k), group_ids=["claims"]
        )
        candidates = list(getattr(results, "nodes", []))
    except Exception as e:
        logger.warning("resolve: graphiti unavailable for %s: %s — leaving pending", claim_id, e)
        return

    # 2. stance per candidate
    agent = ClaimStanceAgent()
    verdicts = []  # (cand_claim_id, cand_node_uuid, stance)
    for node in candidates:
        cand_claim_id = (node.attributes or {}).get("claim_id")
        if cand_claim_id == claim_id:
            continue
        stance = await agent.run(claim_a=text, claim_b=node.name)
        verdicts.append((cand_claim_id, str(node.uuid), stance))

    # 3. equivalence merge — pending first-resolution only, never for amendments
    if is_first and supersedes_id is None:
        equiv = next((v for v in verdicts if v[2] == "equivalent"), None)
        if equiv:
            into_id = equiv[0]
            await _merge(pool, from_id=claim_id, into_id=into_id, model=settings.llm_model)
            await _emit("claim.merged", {"from": claim_id, "into": into_id,
                                         "source_id": source_id, "verdict": "equivalent"})
            return

    # 4. canonical branch — create node if absent
    if not node_uuid:
        node_uuid = await add_claim_node(
            graphiti=graphiti, claim_text=text, claim_type=claim_type,
            claim_id=claim_id, confidence=confidence,
        )
        if node_uuid:
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE claims SET graphiti_node_uuid=%s, status='resolved', updated_at=NOW() WHERE id=%s",
                    (node_uuid, claim_id))
                await conn.commit()
            await _emit("claim.resolved", {"claim_id": claim_id, "graphiti_node_uuid": node_uuid})
        else:
            logger.warning("resolve: node creation failed for %s — leaving pending", claim_id)
            return

    # explicit SUPERSEDES edge for amendments
    if supersedes_id:
        async with pool.connection() as conn:
            old = await (await conn.execute(
                "SELECT graphiti_node_uuid FROM claims WHERE id=%s", (supersedes_id,))).fetchone()
        if old and old[0]:
            await add_stance_edge(graphiti, node_uuid, str(old[0]), "supersedes")
            await _emit("claim.superseded", {"new_claim_id": claim_id, "superseded_claim_id": str(supersedes_id)})

    # inferred SUPPORTS / CONTRADICTS edges
    for cand_claim_id, cand_uuid, stance in verdicts:
        if stance == "supports":
            await add_stance_edge(graphiti, node_uuid, cand_uuid, "supports")
        elif stance == "contradicts":
            await add_stance_edge(graphiti, node_uuid, cand_uuid, "contradicts")
            await _tag_conflicting(pool, claim_id, cand_uuid)
            await _emit("claim.conflict_detected", {"claim_id": claim_id, "conflicting_node_uuid": cand_uuid})


async def _merge(pool, from_id: str, into_id: str, model: str) -> None:
    """Re-point the pending claim's single source row, log the merge, tombstone — one transaction."""
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE claim_sources cs SET claim_id=%s
            WHERE cs.claim_id=%s
              AND NOT EXISTS (SELECT 1 FROM claim_sources e
                              WHERE e.claim_id=%s AND e.source_id=cs.source_id)
            """,
            (into_id, from_id, into_id))
        await conn.execute(
            "INSERT INTO claim_merges (from_claim_id, into_claim_id, verdict, model) VALUES (%s,%s,'equivalent',%s)",
            (from_id, into_id, model))
        await conn.execute("UPDATE claims SET status='merged', updated_at=NOW() WHERE id=%s", (from_id,))
        await conn.commit()


async def _tag_conflicting(pool, claim_id: str, peer_node_uuid: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE claims SET tags=array_append(tags,'conflicting'), updated_at=NOW() "
            "WHERE id=%s AND NOT ('conflicting'=ANY(tags))", (claim_id,))
        await conn.execute(
            "UPDATE claims SET tags=array_append(tags,'conflicting'), updated_at=NOW() "
            "WHERE graphiti_node_uuid=%s AND NOT ('conflicting'=ANY(tags))", (peer_node_uuid,))
        await conn.commit()
    await _emit("claim.tag_changed", {"claim_id": claim_id, "tag": "conflicting", "action": "added"})
```

- [ ] **Step 5: Rewrite `backend/worker.py`:**

```python
"""Background worker: polls jobs, dispatches with bounded concurrency.
SELECT FOR UPDATE SKIP LOCKED so multiple workers coexist safely."""
import asyncio
import logging

from backend.config import settings
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
_worker_task: asyncio.Task | None = None


async def enqueue_resolve(claim_id: str, description: str = "") -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s)",
            (claim_id, description))
        await conn.commit()


async def _claim_job():
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """
            UPDATE jobs SET status='running', updated_at=NOW()
            WHERE id = (SELECT id FROM jobs WHERE status='pending'
                        ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, claim_id, job_type
            """)).fetchone()
        await conn.commit()
    return (str(row[0]), str(row[1]), row[2]) if row else None


async def _mark_job(job_id: str, status: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("UPDATE jobs SET status=%s, updated_at=NOW() WHERE id=%s", (status, job_id))
        await conn.commit()


async def _worker_loop(semaphore: asyncio.Semaphore) -> None:
    while True:
        try:
            claimed = await _claim_job()
            if not claimed:
                await asyncio.sleep(settings.worker_poll_interval)
                continue
            job_id, claim_id, job_type = claimed
            async with semaphore:
                try:
                    if job_type == "resolve":
                        from backend.resolve import run_resolve
                        await run_resolve(claim_id)
                    await _mark_job(job_id, "completed")
                except Exception as e:
                    logger.error("job %s failed: %s", job_id, e)
                    await _mark_job(job_id, "failed")
                await asyncio.sleep(settings.resolve_job_delay)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("worker loop error: %s", e)
            await asyncio.sleep(settings.worker_poll_interval)


async def start_worker() -> None:
    global _worker_task
    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    _worker_task = asyncio.create_task(_worker_loop(semaphore))
    logger.info("worker started (concurrency=%d)", settings.worker_concurrency)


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

- [ ] **Step 6: Run tests** — `pixi run pytest backend/tests/test_resolve.py -v`. Expected: 4 PASS (skip if no DB).

- [ ] **Step 7: Run the resolution-engine tests together** — `pixi run pytest backend/tests/test_scoring.py backend/tests/test_claim_stance.py backend/tests/test_resolve.py -v`. Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add backend/config.py backend/worker.py backend/resolve.py backend/tests/test_resolve.py
git commit -m "feat(M1): resolve worker + runner — node retrieval, 4-way stance, merge/edges/tags"
```

---

## Chunk 4: Events, Query, Integration, Cleanup

### Task 10: Events — claim event strings

`backend/events.py` is generic (`emit`/`register_webhook`/`_webhooks`/`_deliver`) and needs no change. Only the tests get the new event names.

**Files:**
- Rewrite: `backend/tests/test_events.py`

- [ ] **Step 1: Replace `backend/tests/test_events.py`:**

```python
import asyncio
from unittest.mock import AsyncMock, patch
from backend.events import _webhooks, emit, register_webhook


async def test_register_webhook():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/hook")
    assert "claim.created" in _webhooks


async def test_register_with_secret():
    _webhooks.clear()
    register_webhook("claim.merged", "http://example.com/hook", secret="s3cr3t")
    assert _webhooks["claim.merged"][0]["secret"] == "s3cr3t"


async def test_emit_delivers_to_registered():
    _webhooks.clear()
    register_webhook("claim.resolved", "http://example.com/hook")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.resolved", {"claim_id": "1"})
        await asyncio.sleep(0)
    deliver.assert_called_once()


async def test_emit_wildcard():
    _webhooks.clear()
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.conflict_detected", {"claim_id": "1"})
        await asyncio.sleep(0)
    deliver.assert_called_once()


async def test_emit_no_webhook_no_raise():
    _webhooks.clear()
    await emit("claim.superseded", {"claim_id": "1"})


async def test_emit_specific_and_wildcard():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/specific")
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.created", {"claim_id": "1"})
        await asyncio.sleep(0)
    assert deliver.call_count == 2
```

- [ ] **Step 2: Run** — `pixi run pytest backend/tests/test_events.py -v`. Expected: 6 PASS.

- [ ] **Step 3: Commit**

```bash
git add backend/tests/test_events.py
git commit -m "test(M1): claim event strings — created/resolved/merged/conflict_detected/superseded"
```

---

### Task 11: Query Endpoint — canonical-claims-native

**Files:**
- Rewrite: `backend/api/query.py`
- Modify: `backend/main.py` (register query router)
- Rewrite: `backend/tests/test_query.py`

- [ ] **Step 1: Replace `backend/tests/test_query.py`:**

```python
from httpx import AsyncClient, ASGITransport
from backend.main import app


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_query_shape_or_unavailable():
    async with _client() as c:
        r = await c.post("/query", json={"query": "transformer attention complexity"})
    # 503 when Graphiti/LLM unavailable in CI; 200 otherwise
    assert r.status_code in (200, 503)
    if r.status_code == 200:
        d = r.json()
        assert {"query", "answer", "ranked_claims"} <= set(d.keys())
        assert isinstance(d["ranked_claims"], list)
        for claim in d["ranked_claims"]:
            assert {"id", "text", "confidence", "source_count", "rank_score"} <= set(claim.keys())
```

- [ ] **Step 2: Run to confirm failure** — `pixi run pytest backend/tests/test_query.py -v`. Expected: fail (old `group_ids=["papers"]` / `paper_id` shape) or 404 if router unregistered.

- [ ] **Step 3: Rewrite `backend/api/query.py`:**

```python
import logging
import os

from fastapi import APIRouter, HTTPException
from litellm import acompletion
from pydantic import BaseModel

from backend.config import settings
from backend.constants import QUERY_DEFAULT_LIMIT
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.resolve import _node_search_config  # shared node-search recipe (threshold + limit)
from backend.scoring.ranking import rank_claim

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/query", tags=["query"])
os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)


class QueryRequest(BaseModel):
    query: str
    limit: int = QUERY_DEFAULT_LIMIT


class RankedClaim(BaseModel):
    id: str
    text: str
    claim_type: str
    confidence: float
    source_count: int
    rank_score: float


class QueryResponse(BaseModel):
    query: str
    answer: str
    ranked_claims: list[RankedClaim]


@router.post("", response_model=QueryResponse)
async def query_claims(request: QueryRequest):
    try:
        g = await get_graphiti()
        results = await g.search_(
            query=request.query, config=_node_search_config(request.limit), group_ids=["claims"]
        )
        nodes = list(getattr(results, "nodes", []))
    except Exception as e:
        logger.error("query search failed: %s", e)
        raise HTTPException(503, "Search unavailable")

    if not nodes:
        return QueryResponse(query=request.query, answer="No relevant claims found.", ranked_claims=[])

    ranked = await _rank_nodes(nodes, request.limit)
    context = "\n".join(f"- [confidence {c.confidence:.2f}] {c.text}" for c in ranked)

    try:
        resp = await acompletion(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": (
                    "You are a research assistant. Answer using only the provided claims. "
                    "Each carries a confidence score — reflect uncertainty where it is low. Be concise.")},
                {"role": "user", "content": f"Claims:\n{context}\n\nQuestion: {request.query}"},
            ],
        )
        answer = resp.choices[0].message.content
    except Exception as e:
        logger.error("query synthesis failed: %s", e)
        raise HTTPException(503, "LLM synthesis unavailable")

    return QueryResponse(query=request.query, answer=answer, ranked_claims=ranked)


async def _rank_nodes(nodes, limit: int) -> list[RankedClaim]:
    """Map candidate claim NODES back to canonical PostgreSQL rows (resolved only — merged
    claims have no node and never appear), then rank by confidence * relevance * recency."""
    claim_ids = [(n.attributes or {}).get("claim_id") for n in nodes]
    claim_ids = [c for c in claim_ids if c]
    if not claim_ids:
        return []
    # Per-node cosine isn't exposed by RRF; approximate relevance by retrieval position.
    relevance = {cid: max(0.1, 1.0 - i / len(claim_ids)) for i, cid in enumerate(claim_ids)}
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            rows = await (await conn.execute(
                """
                SELECT c.id, c.text, c.claim_type, c.confidence, c.created_at,
                       (SELECT COUNT(*) FROM claim_sources cs WHERE cs.claim_id = c.id)
                FROM claims c
                WHERE c.id = ANY(%s::uuid[]) AND c.status = 'resolved'
                """,
                (claim_ids,))).fetchall()
    except Exception as e:
        logger.warning("query ranking fetch failed: %s", e)
        return []

    scored = [(rank_claim(r[3], relevance.get(str(r[0]), 0.5), r[4]), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        RankedClaim(id=str(r[0]), text=r[1], claim_type=r[2], confidence=r[3],
                    source_count=int(r[5]), rank_score=round(s, 4))
        for s, r in scored[:limit]
    ]
```

- [ ] **Step 4: Register the query router in `backend/main.py`** — add import + `app.include_router(query_router)`:

```python
from backend.api.query import router as query_router  # noqa: E402
# ...
app.include_router(query_router)
```

- [ ] **Step 5: Run tests** — `pixi run pytest backend/tests/test_query.py -v`. Expected: PASS (200 or 503).

- [ ] **Step 6: Commit**

```bash
git add backend/api/query.py backend/main.py backend/tests/test_query.py
git commit -m "feat(M1): query endpoint — canonical claims via node search, source_count, merged invisible"
```

---

### Task 12: Integration Tests — full claim lifecycle

**Files:**
- Create: `backend/tests/test_integration.py`

- [ ] **Step 1: Create `backend/tests/test_integration.py`:**

```python
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from httpx import AsyncClient, ASGITransport
from backend.main import app
from backend.db.postgres import get_pool

BASE = {"source_type": "arxiv", "claim_type": "empirical"}


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _node(claim_id, uuid, name):
    return SimpleNamespace(attributes={"claim_id": claim_id}, uuid=uuid, name=name)


def _fake_graphiti(nodes):
    g = SimpleNamespace()
    g.search_ = AsyncMock(return_value=SimpleNamespace(nodes=nodes, edges=[], episodes=[]))
    return g


async def test_submit_resolve_canonical_then_challenge(db_available):
    """Submit -> resolve with no candidates -> canonical node -> challenge enqueues a job."""
    from backend.resolve import run_resolve
    async with _client() as c:
        created = await c.post("/claims", json={
            **BASE, "source_url": "https://arxiv.org/abs/int-canon",
            "text": "BERT reaches 86.7 on GLUE"})
        assert created.status_code == 201
        cid = created.json()["id"]
        assert created.json()["status"] == "pending"

        with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=_fake_graphiti([]))), \
             patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-int-1")):
            await run_resolve(cid)

        got = await c.get(f"/claims/{cid}")
        assert got.json()["status"] == "resolved"
        assert len(got.json()["sources"]) == 1

        ch = await c.post(f"/claims/{cid}/challenge")
        assert ch.status_code == 200
        job_id = ch.json()["job_id"]

    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT job_type FROM jobs WHERE id=%s", (job_id,))).fetchone()
    assert row[0] == "resolve"


async def test_equivalent_second_submission_merges(db_available):
    """Two near-identical claims from different sources -> second merges into first."""
    from backend.resolve import run_resolve
    async with _client() as c:
        a = await c.post("/claims", json={
            **BASE, "source_url": "https://arxiv.org/abs/int-eq-a", "text": "Attention is O(n^2)"})
        a_id = a.json()["id"]
        with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=_fake_graphiti([]))), \
             patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-eq-a")):
            await run_resolve(a_id)

        b = await c.post("/claims", json={
            **BASE, "source_url": "https://arxiv.org/abs/int-eq-b",
            "text": "Self-attention scales quadratically with sequence length"})
        b_id = b.json()["id"]
        g = _fake_graphiti([_node(a_id, "node-eq-a", "Attention is O(n^2)")])
        with patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)), \
             patch("backend.resolve.ClaimStanceAgent.run", new=AsyncMock(return_value="equivalent")):
            await run_resolve(b_id)

        # b is now a tombstone pointing at a
        b_detail = await c.get(f"/claims/{b_id}")
        assert b_detail.json()["status"] == "merged"
        assert b_detail.json()["merged_into"] == a_id

        # a now backed by both sources and lists b in merged_from
        a_detail = await c.get(f"/claims/{a_id}")
        assert a_detail.json()["source_count"] == 2
        assert b_id in a_detail.json()["merged_from"]

        # default list hides the merged tombstone
        listed = await c.get("/claims?status=resolved")
        assert all(i["id"] != b_id for i in listed.json()["items"])


async def test_conflicting_tag_filterable(db_available):
    """A [conflicting]-tagged claim is retrievable via ?tag=conflicting."""
    pool = await get_pool()
    async with pool.connection() as conn:
        s = await (await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s,'url') RETURNING id",
            ("https://ex.com/int-conf",))).fetchone()
        cid = await (await conn.execute(
            "INSERT INTO claims (text, claim_type, status, tags) "
            "VALUES (%s,'conceptual','resolved','{preliminary,conflicting}') RETURNING id",
            ("Disputed claim about compositional generalization",))).fetchone()
        await conn.execute(
            "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s,%s,%s)",
            (str(cid[0]), str(s[0]), "Disputed claim"))
        await conn.commit()
    async with _client() as c:
        r = await c.get("/claims?tag=conflicting")
    assert any(i["id"] == str(cid[0]) for i in r.json()["items"])
```

- [ ] **Step 2: Run** — `pixi run pytest backend/tests/test_integration.py -v`. Expected: 3 PASS (skip if no DB).

- [ ] **Step 3: Commit**

```bash
git add backend/tests/test_integration.py
git commit -m "test(M1): integration — submit/resolve/merge/challenge lifecycle + conflicting filter"
```

---

### Task 13: Delete All Paper-Centric Code

**Files to delete** (production + tests):

- [ ] **Step 1: Remove the files:**

```bash
git rm backend/api/papers.py \
       backend/agents/peer_review.py \
       backend/agents/adversarial.py \
       backend/agents/claim_extractor.py \
       backend/extraction.py \
       backend/verification.py \
       backend/tests/test_adversarial.py \
       backend/tests/test_peer_review.py \
       backend/tests/test_verification.py \
       backend/tests/test_claim_extractor.py \
       backend/tests/test_claims_api.py
```

**Kept deliberately** (not paper-*behavior*, still useful):
- `backend/api/webhooks.py` — backs the events layer.
- `backend/tests/test_webhooks_api.py` — generic webhook-registration coverage; it only uses paper event *strings*, so it's retained and the strings are renamed in Step 2.
- `backend/tests/test_claims_eval.py` — depends only on `cosine_similarity` (kept in `ranking.py`) + an embedding-quality fixture; it's the only dedup/embedding calibration test. Keep it.

- [ ] **Step 2: Rename paper event strings in `backend/tests/test_webhooks_api.py`** — replace the opaque paper event names with claim ones so the kept webhook test stays meaningful: `paper.submitted` → `claim.created`, `paper.verified` → `claim.resolved` (and any other `paper.*` literal → the nearest `claim.*` from the event table in the spec). Run `pixi run pytest backend/tests/test_webhooks_api.py -v` and confirm PASS.

- [ ] **Step 3: Grep for dangling references** — confirm nothing still imports the deleted modules:

```bash
grep -rn "import" backend --include=*.py \
  | grep -E "papers|peer_review|adversarial|claim_extractor|extraction|verification" \
  | grep -v "conflict"
```

Expected: no `import` lines referencing the deleted modules. If `backend/main.py` still imports `papers_router`, remove that line (it should already be gone from the Task 3 rewrite). `backend/worker.py` no longer references `run_verification`/`run_extraction` after the Task 9 rewrite.

- [ ] **Step 4: Run the full suite** — `pixi run pytest backend/tests/ -v --ignore=backend/tests/test_connections.py`. Expected: all PASS, no ImportError from deleted modules.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat(M1): remove all paper-centric code — papers API, extraction, verification, paper agents"
```

---

### Task 14: Update Milestone Checklist + DoD

**Files:**
- Modify: `planning/milestones/M1-claims-platform.md`

- [ ] **Step 1: Mark T1–T11 done**, change `**Status:**` to `Complete`, and amend two lines to match the canonical-claims design:
  - **Event list** — add `claim.resolved` and `claim.merged` to the event/webhook bullet.
  - **Constitutional DoD** — replace *"Constitutional claims exist in the graph and can only be written by admin"* with: *"Constitutional claims are tagged `[constitutional]` and carry a `SUPERSEDES` edge on amendment; admin-only write is enforced in M3 (auth deferred)."*
  - Add a note under Scope: *"Implemented per `docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md` — claims are canonical (one node per meaning); sources attach many-to-one; dedup is an LLM equivalence verdict, logged and reversible."*

- [ ] **Step 2: Commit**

```bash
git add planning/milestones/M1-claims-platform.md
git commit -m "docs: mark M1 complete — canonical claims, source-aware dedup"
```

---

## Done — Definition of Done (whole plan)

- A claim with a source ref can be submitted (`pending`), resolved into a canonical node or merged, retrieved, and challenged via API.
- Two near-identical claims from different sources resolve to **one canonical claim** backed by both sources; the merge is logged in `claim_merges` and reversible; the tombstone is reachable by id and hidden from list/query.
- Two conflicting claims get `CONTRADICTS` edges and `[conflicting]` tags.
- Constitutional claims are tagged and carry `SUPERSEDES` on amendment (admin-only deferred to M3).
- All paper-centric endpoints, agents, and models are removed.
- `init_postgres()` is idempotent; the hard cut is `pixi run db-reset`.
- Full test suite passes (DB/Graphiti-dependent tests skip cleanly when infra is down).
