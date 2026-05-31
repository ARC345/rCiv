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
            assert {
                "id",
                "text",
                "claim_type",
                "confidence",
                "source_count",
                "rank_score",
            } <= set(claim.keys())


async def test_query_limit_out_of_bounds_422():
    async with _client() as c:
        r = await c.post("/query", json={"query": "x", "limit": 99999})
    assert r.status_code == 422
