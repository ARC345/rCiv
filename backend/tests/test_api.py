from uuid import uuid4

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
        created = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/t4-byid",
                "text": "Unique t4 by-id claim",
            },
        )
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


async def test_challenge_returns_job_id():
    async with client() as c:
        created = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/t5-ch",
                "text": "Unique t5 challenge claim",
            },
        )
        cid = created.json()["id"]
        r = await c.post(f"/claims/{cid}/challenge")
    assert r.status_code == 200
    assert "job_id" in r.json()
    assert r.json()["claim_id"] == cid


async def test_challenge_404():
    async with client() as c:
        r = await c.post("/claims/00000000-0000-0000-0000-000000000000/challenge")
    assert r.status_code == 404


async def test_get_source_with_claim_count():
    url = "https://arxiv.org/abs/t6-src"
    async with client() as c:
        created = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": url,
                "source_title": "Attention Is All You Need",
                "text": "Unique t6 source claim",
            },
        )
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


async def test_list_invalid_status_422():
    async with client() as c:
        r = await c.get("/claims?status=bogus")
    assert r.status_code == 422


async def test_source_lookup_by_url():
    url = f"https://arxiv.org/abs/m2-lookup-{uuid4().hex[:8]}"  # unique per run (shared session DB)
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "source_url": url})
        assert r.status_code == 201
        r = await c.get("/sources", params={"url": url})
    assert r.status_code == 200
    d = r.json()
    assert d["url"] == url
    assert d["source_type"] == "arxiv"
    assert d["claim_count"] == 1


async def test_source_lookup_unknown_url_404():
    async with client() as c:
        r = await c.get("/sources", params={"url": "https://arxiv.org/abs/m2-nope"})
    assert r.status_code == 404


async def test_arxiv_source_gets_arxiv_seed_tag():
    async with client() as c:
        r = await c.post(
            "/claims", json={**BASE, "source_url": "https://arxiv.org/abs/m2-tag-1"}
        )
    assert r.status_code == 201
    assert "arxiv-seed" in r.json()["tags"]


async def test_non_arxiv_source_no_arxiv_seed_tag():
    async with client() as c:
        r = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://example.com/m2-tag-2",
                "source_type": "url",
            },
        )
    assert r.status_code == 201
    assert "arxiv-seed" not in r.json()["tags"]


async def test_claims_filter_by_arxiv_seed_tag():
    async with client() as c:
        await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/m2-tag-3",
                "text": "Tag filter probe claim M2",
            },
        )
        r = await c.get("/claims", params={"tag": "arxiv-seed"})
    assert r.status_code == 200
    assert any("arxiv-seed" in i["tags"] for i in r.json()["items"])


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/claims/not-a-uuid"),
        ("GET", "/claims?source_id=not-a-uuid"),
        ("POST", "/claims/not-a-uuid/challenge"),
        ("GET", "/sources/not-a-uuid"),
    ],
)
async def test_malformed_id_is_422(method, path):
    async with client() as c:
        assert (await c.request(method, path)).status_code == 422


@pytest.mark.parametrize(
    "extra",
    [
        {"text": ""},
        {"text": "x" * 2001},
        {"supersedes_id": "not-a-uuid"},
        {"supersedes_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
async def test_invalid_claim_input_is_422(extra):
    async with client() as c:
        assert (await c.post("/claims", json={**BASE, **extra})).status_code == 422


async def test_oversized_query_is_422():
    async with client() as c:
        r = await c.post("/query", json={"query": "x" * 2001})
    assert r.status_code == 422
