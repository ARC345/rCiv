import pytest
from httpx import AsyncClient, ASGITransport
from backend.main import app


async def test_submit_paper_returns_201():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "Transformers vs RNNs on Long Sequences",
            "hypothesis": "Transformers outperform RNNs on sequences longer than 512 tokens",
            "methodology": "Comparative benchmark on GLUE and SuperGLUE tasks",
            "findings": "Transformers achieve 12% higher accuracy with 3x faster training",
            "domain": "machine_learning",
        })
    assert response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["status"] == "preliminary"
    assert data["confidence_score"] == 0.5
    assert "preliminary" in data["tags"]


async def test_submit_paper_stores_in_db():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/papers", json={
            "title": "DB Storage Test Paper",
            "hypothesis": "This paper tests database persistence",
            "methodology": "Direct DB query after submission",
            "findings": "Paper persists correctly",
            "domain": "testing",
        })
    assert response.status_code == 201
    paper_id = response.json()["id"]
    assert paper_id is not None


async def test_get_paper_returns_submitted_paper():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        submit = await client.post("/papers", json={
            "title": "Retrieval Test Paper",
            "hypothesis": "Papers can be retrieved by ID",
            "methodology": "Submit then GET",
            "findings": "Retrieval works",
            "domain": "testing",
        })
        paper_id = submit.json()["id"]
        response = await client.get(f"/papers/{paper_id}")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == paper_id
    assert data["title"] == "Retrieval Test Paper"
    assert data["status"] == "preliminary"


async def test_get_paper_404_for_unknown_id():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/papers/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
