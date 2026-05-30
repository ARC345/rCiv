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
