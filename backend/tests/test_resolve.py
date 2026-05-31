from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from backend.db.postgres import get_pool


async def _mk_source(conn, url):
    r = await conn.execute(
        "INSERT INTO sources (url, source_type) VALUES (%s,'url') "
        "ON CONFLICT (url) DO UPDATE SET url=EXCLUDED.url RETURNING id",
        (url,),
    )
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
    g.search_ = AsyncMock(
        return_value=SimpleNamespace(nodes=nodes, edges=[], episodes=[])
    )
    return g


async def test_resolve_equivalent_merges(db_available):
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-eq-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-eq-new")
        canon = await _mk_claim(
            conn, s1, "Attention is O(n^2)", status="resolved", node_uuid="node-canon"
        )
        pending = await _mk_claim(conn, s2, "Self-attention scales quadratically")

    g = _fake_graphiti([_node(canon, "node-canon", "Attention is O(n^2)")])
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch(
            "backend.resolve.ClaimStanceAgent.run",
            new=AsyncMock(return_value="equivalent"),
        ),
    ):
        await run_resolve(pending)

    async with pool.connection() as conn:
        st = await (
            await conn.execute("SELECT status FROM claims WHERE id=%s", (pending,))
        ).fetchone()
        mg = await (
            await conn.execute(
                "SELECT into_claim_id FROM claim_merges WHERE from_claim_id=%s",
                (pending,),
            )
        ).fetchone()
    assert st[0] == "merged"
    assert mg is not None and str(mg[0]) == canon


async def test_resolve_no_candidates_creates_node(db_available):
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-nocand")
        cid = await _mk_claim(conn, s, "A wholly novel claim about widgets")

    g = _fake_graphiti([])
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")),
    ):
        await run_resolve(cid)

    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT status, graphiti_node_uuid FROM claims WHERE id=%s", (cid,)
            )
        ).fetchone()
    assert row[0] == "resolved" and row[1] == "node-new"


async def test_resolve_contradicts_tags_conflicting(db_available):
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-con-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-con-new")
        canon = await _mk_claim(
            conn,
            s1,
            "Transformers generalize compositionally",
            status="resolved",
            node_uuid="node-c",
        )
        pending = await _mk_claim(
            conn, s2, "Transformers do not generalize compositionally"
        )

    g = _fake_graphiti(
        [_node(canon, "node-c", "Transformers generalize compositionally")]
    )
    edge = AsyncMock(return_value=True)
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch(
            "backend.resolve.ClaimStanceAgent.run",
            new=AsyncMock(return_value="contradicts"),
        ),
        patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")),
        patch("backend.resolve.add_stance_edge", new=edge),
    ):
        await run_resolve(pending)

    async with pool.connection() as conn:
        new_tags = (
            await (
                await conn.execute("SELECT tags FROM claims WHERE id=%s", (pending,))
            ).fetchone()
        )[0]
        canon_tags = (
            await (
                await conn.execute("SELECT tags FROM claims WHERE id=%s", (canon,))
            ).fetchone()
        )[0]
    assert "conflicting" in new_tags and "conflicting" in canon_tags
    assert (
        edge.await_args.kwargs.get("stance") == "contradicts"
        or "contradicts" in edge.await_args.args
    )


async def test_resolve_graphiti_unavailable_is_noop(db_available):
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-nograph")
        cid = await _mk_claim(conn, s, "Claim with no graph backend")

    with patch(
        "backend.resolve.get_graphiti",
        new=AsyncMock(side_effect=Exception("unavailable")),
    ):
        await run_resolve(cid)  # must not raise

    async with pool.connection() as conn:
        st = (
            await (
                await conn.execute("SELECT status FROM claims WHERE id=%s", (cid,))
            ).fetchone()
        )[0]
    assert st == "pending"  # left for retry/challenge


async def test_resolve_merged_tombstone_is_skipped(db_available):
    """A re-delivered resolve job for a merged claim must NOT resurrect it
    (no node creation, status stays 'merged') — guards the at-least-once path."""
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-merged-skip")
        cid = await _mk_claim(
            conn, s, "Already-merged tombstone claim", status="merged"
        )

    add_node = AsyncMock(return_value="node-should-not-be-created")
    g = _fake_graphiti([])
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch("backend.resolve.add_claim_node", new=add_node),
    ):
        await run_resolve(cid)  # must not raise, must be a no-op

    add_node.assert_not_awaited()
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT status, graphiti_node_uuid FROM claims WHERE id=%s", (cid,)
            )
        ).fetchone()
    assert row[0] == "merged" and row[1] is None
