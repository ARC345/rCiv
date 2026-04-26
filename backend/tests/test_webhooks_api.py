from httpx import AsyncClient, ASGITransport

from backend.events import _webhooks
from backend.main import app


async def test_register_webhook_returns_201():
    _webhooks.clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/webhooks",
            json={
                "event_type": "paper.submitted",
                "url": "http://example.com/hook",
            },
        )
    assert response.status_code == 201
    data = response.json()
    assert data["registered"] is True
    assert data["event_type"] == "paper.submitted"
    assert data["url"] == "http://example.com/hook"


async def test_register_webhook_persists_in_registry():
    _webhooks.clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await client.post(
            "/webhooks",
            json={
                "event_type": "paper.verified",
                "url": "http://example.com/verified",
            },
        )
    assert "paper.verified" in _webhooks


async def test_register_webhook_missing_url_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/webhooks", json={"event_type": "paper.submitted"}
        )
    assert response.status_code == 422


async def test_register_webhook_missing_event_type_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/webhooks", json={"url": "http://example.com/hook"}
        )
    assert response.status_code == 422
