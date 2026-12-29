from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from httpx import AsyncClient, ASGITransport
import pytest
from backend.main import app
from backend.db.postgres import get_pool

BASE = {"source_type": "arxiv", "claim_type": "empirical"}


@pytest.fixture(autouse=True)
def _stub_recompute_confidence():
    # These tests mock the graph (fake graphiti has no .driver). Confidence recompute
    # reads the real graph and is covered by test_confidence_recompute.py; stub it so
    # resolve's edge/merge/tag logic is tested in isolation.
    with patch(
        "backend.resolve.recompute_claim_confidence", new=AsyncMock(return_value=0.0)
    ):
        yield


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _node(claim_id, uuid, name):
    return SimpleNamespace(
        attributes={"claim_id": claim_id, "claim_type": BASE["claim_type"]},
        uuid=uuid,
        name=name,
    )


def _fake_graphiti(nodes):
    g = SimpleNamespace()
    g.search_ = AsyncMock(
        return_value=SimpleNamespace(nodes=nodes, edges=[], episodes=[])
    )
    return g


async def test_submit_resolve_canonical_then_challenge(db_available):
    """Submit -> resolve with no candidates -> canonical node -> challenge enqueues a job."""
    from backend.resolve import run_resolve

    async with _client() as c:
        created = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/int-canon",
                "text": "BERT reaches 86.7 on GLUE",
            },
        )
        assert created.status_code == 201
        cid = created.json()["id"]
        assert created.json()["status"] == "pending"

        with (
            patch(
                "backend.resolve.get_graphiti",
                new=AsyncMock(return_value=_fake_graphiti([])),
            ),
            patch(
                "backend.resolve.add_claim_node",
                new=AsyncMock(return_value="node-int-1"),
            ),
        ):
            await run_resolve(cid)

        got = await c.get(f"/claims/{cid}")
        assert got.json()["status"] == "resolved"
        assert len(got.json()["sources"]) == 1

        ch = await c.post(f"/claims/{cid}/challenge")
        assert ch.status_code == 200
        job_id = ch.json()["job_id"]

    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT job_type FROM jobs WHERE id=%s", (job_id,))
        ).fetchone()
    assert row[0] == "resolve"


async def test_equivalent_second_submission_merges(db_available):
    """Two near-identical claims from different sources -> second merges into first."""
    from backend.resolve import run_resolve

    async with _client() as c:
        a = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/int-eq-a",
                "text": "Attention is O(n^2)",
            },
        )
        a_id = a.json()["id"]
        with (
            patch(
                "backend.resolve.get_graphiti",
                new=AsyncMock(return_value=_fake_graphiti([])),
            ),
            patch(
                "backend.resolve.add_claim_node",
                new=AsyncMock(return_value="node-eq-a"),
            ),
        ):
            await run_resolve(a_id)

        b = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/int-eq-b",
                "text": "Self-attention scales quadratically with sequence length",
            },
        )
        b_id = b.json()["id"]
        g = _fake_graphiti([_node(a_id, "node-eq-a", "Attention is O(n^2)")])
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
        s = await (
            await conn.execute(
                "INSERT INTO sources (url, source_type) VALUES (%s,'url') "
                "ON CONFLICT (url) DO UPDATE SET url=EXCLUDED.url RETURNING id",
                ("https://ex.com/int-conf",),
            )
        ).fetchone()
        cid = await (
            await conn.execute(
                "INSERT INTO claims (text, claim_type, status, tags) "
                "VALUES (%s,'conceptual','resolved','{preliminary,conflicting}') RETURNING id",
                ("Disputed claim about compositional generalization",),
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s,%s,%s)",
            (str(cid[0]), str(s[0]), "Disputed claim"),
        )
        await conn.commit()
    async with _client() as c:
        r = await c.get("/claims?tag=conflicting")
    assert any(i["id"] == str(cid[0]) for i in r.json()["items"])
