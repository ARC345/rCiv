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
