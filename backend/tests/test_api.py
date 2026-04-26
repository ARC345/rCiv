import uuid
import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app

BASE_PAPER = {
    "title": "Transformers vs RNNs on Long Sequences",
    "hypothesis": "Transformers outperform RNNs on sequences longer than 512 tokens",
    "methodology": "Comparative benchmark on GLUE and SuperGLUE tasks",
    "findings": "Transformers achieve 12% higher accuracy with 3x faster training",
    "domain": "machine_learning",
}


# ── Health ────────────────────────────────────────────────────────────────────


async def test_health():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ── Submit paper ──────────────────────────────────────────────────────────────


async def test_submit_paper_returns_201():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/papers", json=BASE_PAPER)
    assert response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["status"] == "preliminary"
    assert data["confidence_score"] == 0.5
    assert data["status"] == "preliminary"
    assert "tags" in data


async def test_submit_paper_response_has_all_fields():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/papers", json=BASE_PAPER)
    assert response.status_code == 201
    data = response.json()
    for field in (
        "id",
        "title",
        "hypothesis",
        "methodology",
        "findings",
        "domain",
        "status",
        "confidence_score",
        "tags",
    ):
        assert field in data, f"missing field: {field}"


async def test_submit_paper_echoes_submitted_content():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/papers", json=BASE_PAPER)
    assert response.status_code == 201
    data = response.json()
    assert data["title"] == BASE_PAPER["title"]
    assert data["hypothesis"] == BASE_PAPER["hypothesis"]
    assert data["methodology"] == BASE_PAPER["methodology"]
    assert data["findings"] == BASE_PAPER["findings"]
    assert data["domain"] == BASE_PAPER["domain"]


async def test_submit_paper_missing_required_field_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/papers",
            json={
                "title": "No hypothesis here",
                "methodology": "None",
                "findings": "None",
                "domain": "testing",
            },
        )
    assert response.status_code == 422


async def test_submit_paper_empty_body_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/papers", json={})
    assert response.status_code == 422


async def test_submit_paper_id_is_valid_uuid():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/papers", json=BASE_PAPER)
    assert response.status_code == 201
    returned_id = response.json()["id"]
    uuid.UUID(returned_id)  # raises ValueError if not a valid UUID


# ── Retrieve paper ────────────────────────────────────────────────────────────


async def test_get_paper_returns_submitted_paper():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        submit = await client.post("/papers", json=BASE_PAPER)
        paper_id = submit.json()["id"]
        response = await client.get(f"/papers/{paper_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == paper_id
    assert data["title"] == BASE_PAPER["title"]
    assert data["status"] == "preliminary"


async def test_get_paper_roundtrips_all_fields():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        submit = await client.post("/papers", json=BASE_PAPER)
        paper_id = submit.json()["id"]
        response = await client.get(f"/papers/{paper_id}")
    assert response.status_code == 200
    data = response.json()
    for field in ("title", "hypothesis", "methodology", "findings", "domain"):
        assert data[field] == BASE_PAPER[field], f"field mismatch: {field}"
    assert data["confidence_score"] == 0.5
    assert data["status"] == "preliminary"


async def test_get_paper_404_for_unknown_id():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/papers/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


async def test_get_paper_404_detail():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/papers/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    assert "detail" in response.json()


async def test_submit_then_get_returns_same_id():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        submit = await client.post("/papers", json=BASE_PAPER)
        paper_id = submit.json()["id"]
        get = await client.get(f"/papers/{paper_id}")
    assert get.json()["id"] == paper_id


@pytest.mark.asyncio
async def test_submit_paper_enqueues_extraction_job(db_conn):
    from backend.db.postgres import get_pool

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/papers",
            json={
                "title": "Test Extraction Enqueue",
                "hypothesis": "X causes Y",
                "methodology": "RCT",
                "findings": "X significantly causes Y (p<0.01)",
                "domain": "cs.AI",
            },
        )
    assert response.status_code == 201
    paper_id = response.json()["id"]

    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT job_type FROM jobs WHERE paper_id = %s AND job_type = 'extract_claims'",
            (paper_id,),
        )
        row = await result.fetchone()
    assert row is not None
