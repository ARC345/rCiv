from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend.db.postgres import get_pool


@pytest.fixture(autouse=True)
def _stub_recompute_confidence():
    # These tests mock the graph (fake graphiti has no .driver). Confidence recompute
    # reads the real graph and is covered by test_confidence_recompute.py; stub it so
    # resolve's edge/merge/tag logic is tested in isolation.
    with patch(
        "backend.resolve.recompute_claim_confidence", new=AsyncMock(return_value=0.0)
    ):
        yield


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


def _node(claim_id, uuid, name, claim_type="conceptual"):
    return SimpleNamespace(
        attributes={"claim_id": claim_id, "claim_type": claim_type},
        uuid=uuid,
        name=name,
    )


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
        patch(
            "backend.resolve.MergeConfirmAgent.run",
            new=AsyncMock(return_value=True),
        ),
    ):
        await run_resolve(pending)

    async with pool.connection() as conn:
        st = await (
            await conn.execute("SELECT status FROM claims WHERE id=%s", (pending,))
        ).fetchone()
        mg = await (
            await conn.execute(
                "SELECT into_claim_id, model FROM claim_merges WHERE from_claim_id=%s",
                (pending,),
            )
        ).fetchone()
    assert st[0] == "merged"
    assert mg is not None and str(mg[0]) == canon
    from backend.config import settings

    assert mg[1] == settings.merge_confirm_model  # confirm model made the final call


async def test_resolve_confirm_rejection_downgrades_to_supports(db_available):
    """Stance says equivalent but the confirm agent disagrees → no merge;
    the relation is preserved as a SUPPORTS edge instead."""
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-rej-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-rej-new")
        canon = await _mk_claim(
            conn,
            s1,
            "Piper decouples strategy from runtime",
            status="resolved",
            node_uuid="node-rej",
        )
        pending = await _mk_claim(conn, s2, "Piper compiles per-device plans via IR")

    g = _fake_graphiti(
        [_node(canon, "node-rej", "Piper decouples strategy from runtime")]
    )
    edge = AsyncMock(return_value=True)
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch(
            "backend.resolve.ClaimStanceAgent.run",
            new=AsyncMock(return_value="equivalent"),
        ),
        patch(
            "backend.resolve.MergeConfirmAgent.run",
            new=AsyncMock(return_value=False),
        ),
        patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")),
        patch("backend.resolve.add_stance_edge", new=edge),
    ):
        await run_resolve(pending)

    async with pool.connection() as conn:
        st = (
            await (
                await conn.execute("SELECT status FROM claims WHERE id=%s", (pending,))
            ).fetchone()
        )[0]
        mg = await (
            await conn.execute(
                "SELECT 1 FROM claim_merges WHERE from_claim_id=%s", (pending,)
            )
        ).fetchone()
    assert st == "resolved"  # canonical node created, NOT merged
    assert mg is None
    assert edge.await_count == 1  # downgraded to a supports edge
    assert (
        "supports" in edge.await_args.args
        or edge.await_args.kwargs.get("stance") == "supports"
    )


async def test_resolve_claim_type_mismatch_blocks_merge(db_available):
    """equivalent verdict across different claim_types never merges and never
    even reaches the confirm agent (structural guard)."""
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-type-canon")
        s2 = await _mk_source(conn, "https://ex.com/r-type-new")
        canon = await _mk_claim(
            conn,
            s1,
            "Model achieves 98% precision",
            status="resolved",
            node_uuid="node-type",
        )
        pending = await _mk_claim(conn, s2, "We apply a YOLO-based detector")

    g = _fake_graphiti(
        [
            _node(
                canon,
                "node-type",
                "Model achieves 98% precision",
                claim_type="empirical",
            )
        ]
    )  # pending claim is 'conceptual' (per _mk_claim) — types differ
    confirm = AsyncMock(return_value=True)
    edge = AsyncMock(return_value=True)
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch(
            "backend.resolve.ClaimStanceAgent.run",
            new=AsyncMock(return_value="equivalent"),
        ),
        patch("backend.resolve.MergeConfirmAgent.run", new=confirm),
        patch("backend.resolve.add_claim_node", new=AsyncMock(return_value="node-new")),
        patch("backend.resolve.add_stance_edge", new=edge),
    ):
        await run_resolve(pending)

    confirm.assert_not_awaited()
    async with pool.connection() as conn:
        st = (
            await (
                await conn.execute("SELECT status FROM claims WHERE id=%s", (pending,))
            ).fetchone()
        )[0]
    assert st == "resolved"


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


async def test_resolve_graphiti_unavailable_raises_for_retry(db_available):
    """Infra failure must RAISE so the worker marks the job 'failed' (visible,
    re-enqueueable) — silent completion hid 2,675 unresolved claims on 2026-06-10."""
    from backend.resolve import ResolveInfraError, run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s = await _mk_source(conn, "https://ex.com/r-nograph")
        cid = await _mk_claim(conn, s, "Claim with no graph backend")

    with patch(
        "backend.resolve.get_graphiti",
        new=AsyncMock(side_effect=Exception("unavailable")),
    ):
        with pytest.raises(ResolveInfraError):
            await run_resolve(cid)

    async with pool.connection() as conn:
        st = (
            await (
                await conn.execute("SELECT status FROM claims WHERE id=%s", (cid,))
            ).fetchone()
        )[0]
    assert st == "pending"  # claim untouched, job marked failed by worker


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


async def test_edge_failure_keeps_claim_pending_then_retry_completes(db_available):
    from backend.errors import ResolveInfraError
    from backend.resolve import run_resolve

    pool = await get_pool()
    async with pool.connection() as conn:
        s1 = await _mk_source(conn, "https://ex.com/r-retry-a")
        s2 = await _mk_source(conn, "https://ex.com/r-retry-b")
        peer = await _mk_claim(
            conn, s1, "Peer", status="resolved", node_uuid="node-retry-peer"
        )
        pending = await _mk_claim(conn, s2, "Claim with a failed edge")

    async def status():
        async with pool.connection() as conn:
            return (
                await (
                    await conn.execute(
                        "SELECT status FROM claims WHERE id=%s", (pending,)
                    )
                ).fetchone()
            )[0]

    g = _fake_graphiti([_node(peer, "node-retry-peer", "Peer")])
    node = AsyncMock(return_value="node-retry")
    edge = AsyncMock(side_effect=[False, True])
    with (
        patch("backend.resolve.get_graphiti", new=AsyncMock(return_value=g)),
        patch(
            "backend.resolve.ClaimStanceAgent.run",
            new=AsyncMock(return_value="supports"),
        ),
        patch("backend.resolve.add_claim_node", new=node),
        patch("backend.resolve.add_stance_edge", new=edge),
    ):
        with pytest.raises(ResolveInfraError):
            await run_resolve(pending)
        assert await status() == "pending"
        await run_resolve(pending)
    assert await status() == "resolved"
    assert node.await_count == 1
