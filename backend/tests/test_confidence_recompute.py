from uuid import uuid4

import pytest

from backend.db.postgres import get_pool
from backend.db.graphiti_client import get_graphiti
from backend.db.claims_graph import (
    add_claim_node,
    add_stance_edge,
    count_stance_edges,
)
from backend.errors import ResolveInfraError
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

    node = await add_claim_node(graphiti, "recompute target", "empirical", uuid4(), 0.4)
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


async def test_recompute_reflects_stance_edges():
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    x = await add_claim_node(graphiti, "rc edge target", "empirical", uuid4(), 0.4)
    async with pool.connection() as conn:
        cid = await _insert_claim(conn, "rc edge target", "empirical", x)
        await _add_source(conn, cid, f"http://arxiv/edge/{cid}", "arxiv")
        await conn.commit()
    base = await recompute_claim_confidence(cid, pool, graphiti)

    # a supporting peer raises the score
    p = await add_claim_node(graphiti, "rc support peer", "empirical", uuid4(), 0.4)
    assert await add_stance_edge(graphiti, p, x, "supports", fact="p supports x")
    higher = await recompute_claim_confidence(cid, pool, graphiti)
    assert higher > base

    # a contradicting peer lowers it and adds the conflicting tag
    q = await add_claim_node(graphiti, "rc contra peer", "empirical", uuid4(), 0.4)
    assert await add_stance_edge(graphiti, q, x, "contradicts", fact="q contradicts x")
    lower = await recompute_claim_confidence(cid, pool, graphiti)
    assert lower < higher
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT tags FROM claims WHERE id=%s", (cid,))
        ).fetchone()
    assert "conflicting" in row[0]


async def test_outbound_contradiction_keeps_conflicting_and_lowers_score():
    """The incoming claim in resolve is the SOURCE of its contradicts edge (outbound).
    Symmetric contradiction counting must still flag it conflicting + lower its score."""
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    y = await add_claim_node(graphiti, "outbound contra Y", "empirical", uuid4(), 0.4)
    target = await add_claim_node(
        graphiti, "outbound contra X", "empirical", uuid4(), 0.4
    )
    async with pool.connection() as conn:
        yid = await _insert_claim(conn, "outbound contra Y", "empirical", y)
        await _add_source(conn, yid, f"http://arxiv/oc/{yid}", "arxiv")
        await conn.commit()
    base = await recompute_claim_confidence(yid, pool, graphiti)

    # Y contradicts target: edge is OUTBOUND from Y (Y is source)
    assert await add_stance_edge(
        graphiti, y, target, "contradicts", fact="Y contradicts X"
    )
    after = await recompute_claim_confidence(yid, pool, graphiti)

    assert after < base
    async with pool.connection() as conn:
        tags = (
            await (
                await conn.execute("SELECT tags FROM claims WHERE id=%s", (yid,))
            ).fetchone()
        )[0]
    assert "conflicting" in tags


async def test_graph_failure_raises_and_leaves_row_unchanged():
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    x = await add_claim_node(graphiti, "rc fail target", "empirical", uuid4(), 0.4)
    async with pool.connection() as conn:
        cid = await _insert_claim(conn, "rc fail target", "empirical", x)
        await _add_source(conn, cid, f"http://arxiv/fail/{cid}", "arxiv")
        await conn.commit()
    await recompute_claim_confidence(cid, pool, graphiti)  # known-good baseline
    async with pool.connection() as conn:
        before = await (
            await conn.execute(
                "SELECT confidence, tags FROM claims WHERE id=%s", (cid,)
            )
        ).fetchone()

    class _BrokenDriver:
        @staticmethod
        async def execute_query(*a, **k):
            raise RuntimeError("graph down")

    class _BrokenGraph:
        driver = _BrokenDriver

    with pytest.raises(ResolveInfraError):
        await recompute_claim_confidence(cid, pool, _BrokenGraph)

    async with pool.connection() as conn:
        after = await (
            await conn.execute(
                "SELECT confidence, tags FROM claims WHERE id=%s", (cid,)
            )
        ).fetchone()
    assert after[0] == before[0]
    assert after[1] == before[1]


async def test_repeated_edge_write_is_idempotent():
    """A retry or a challenge must not add evidence a second time."""
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")
    a = await add_claim_node(graphiti, "idem a", "empirical", uuid4(), 0.4)
    b = await add_claim_node(graphiti, "idem b", "empirical", uuid4(), 0.4)
    for _ in range(3):
        assert await add_stance_edge(graphiti, a, b, "supports")
    assert await count_stance_edges(graphiti, b) == (1, 0)
