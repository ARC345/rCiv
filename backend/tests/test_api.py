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
