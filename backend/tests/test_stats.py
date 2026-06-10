from httpx import AsyncClient, ASGITransport
from backend.main import app


def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_stats_shape(db_available):
    async with client() as c:
        r = await c.get("/stats")
    assert r.status_code == 200
    d = r.json()
    assert d["claims"]["total"] >= 0
    assert set(d["claims"]["by_status"]) <= {"pending", "resolved", "merged"}
    assert set(d["claims"]["by_type"]) <= {
        "empirical",
        "methodological",
        "conceptual",
        "boundary",
    }
    assert d["claims"]["conflicting"] >= 0
    assert d["claims"]["arxiv_seed"] >= 0
    assert d["sources"]["total"] >= 0
    assert d["sources"]["arxiv"] >= 0
    assert isinstance(d["jobs"], dict)
    assert d["merges"] >= 0
    # graph section is best-effort: dict when Neo4j is reachable, null otherwise
    assert d["graph"] is None or d["graph"]["nodes"] >= 0
    assert "generated_at" in d


async def test_stats_counts_are_consistent(db_available):
    async with client() as c:
        d = (await c.get("/stats")).json()
    assert d["claims"]["total"] == sum(d["claims"]["by_status"].values())


async def test_dashboard_serves_html():
    async with client() as c:
        r = await c.get("/dashboard")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "RAS" in r.text
