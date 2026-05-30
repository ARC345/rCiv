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
        r = await c.post(
            "/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t3-201"}
        )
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
        r = await c.post(
            "/claims", json={**BASE, "source_url": "https://arxiv.org/abs/t3-src"}
        )
    assert r.status_code == 201
    assert r.json()["source_count"] == 1


async def test_submit_deduplicates_source():
    url = "https://arxiv.org/abs/t3-dedup"
    async with client() as c:
        r1 = await c.post(
            "/claims", json={**BASE, "source_url": url, "text": "Claim A t3"}
        )
        r2 = await c.post(
            "/claims", json={**BASE, "source_url": url, "text": "Claim B t3"}
        )
    # different claims, same source row reused (verified via GET /sources in Task 6)
    assert r1.status_code == 201 and r2.status_code == 201


async def test_submit_constitutional_tag():
    async with client() as c:
        r = await c.post(
            "/claims",
            json={
                "text": "Hospital may birth at most 5 concurrent agents",
                "source_url": "agent://admin",
                "source_type": "agent",
                "claim_type": "conceptual",
                "constitutional": True,
            },
        )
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
