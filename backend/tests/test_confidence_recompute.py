import pytest

from backend.db.postgres import get_pool
from backend.db.graphiti_client import get_graphiti
from backend.db.claims_graph import add_claim_node
from backend.scoring.confidence import recompute_claim_confidence

pytestmark = pytest.mark.integration


async def _stack_up(pool, graphiti) -> bool:
    try:
        async with pool.connection() as conn:
            await conn.execute("SELECT 1")
        await graphiti.driver.execute_query("RETURN 1")
        return True
    except Exception:
        return False


async def _insert_claim(conn, text, ctype, node_uuid, tags=None):
    tags = tags if tags is not None else ["preliminary"]
    row = await (
        await conn.execute(
            "INSERT INTO claims (text, claim_type, confidence, tags, status, graphiti_node_uuid) "
            "VALUES (%s,%s,0.4,%s,'resolved',%s) RETURNING id",
            (text, ctype, tags, node_uuid),
        )
    ).fetchone()
    return str(row[0])


async def _add_source(conn, claim_id, url, stype):
    src = await (
        await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s,%s) "
            "ON CONFLICT (url) DO UPDATE SET url=EXCLUDED.url RETURNING id",
            (url, stype),
        )
    ).fetchone()
    await conn.execute(
        "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s,%s,%s) "
        "ON CONFLICT DO NOTHING",
        (claim_id, str(src[0]), "txt"),
    )


async def test_recompute_writes_score_and_tags():
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    node = await add_claim_node(graphiti, "recompute target", "empirical", "rc-x", 0.4)
    async with pool.connection() as conn:
        cid = await _insert_claim(conn, "recompute target", "empirical", node)
        await _add_source(conn, cid, f"http://arxiv/{cid}", "arxiv")
        await conn.commit()

    score = await recompute_claim_confidence(cid, pool, graphiti)
    assert score == pytest.approx(0.44)  # empirical prior + 1 arxiv source

    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT confidence, tags FROM claims WHERE id=%s", (cid,)
            )
        ).fetchone()
    assert row[0] == pytest.approx(0.44)
    assert "preliminary" in row[1] and "conflicting" not in row[1]
