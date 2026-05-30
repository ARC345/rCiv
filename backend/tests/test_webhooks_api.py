from backend.events import _webhooks, register_webhook
from httpx import AsyncClient, ASGITransport
from backend.main import app


def _clear():
    _webhooks.clear()


async def test_register_webhook_returns_201():
    _clear()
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
    _clear()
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


# ── GET /webhooks ────────────────────────────────────────────────────────────────


async def test_list_webhooks_returns_200():
    _clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/webhooks")
    assert response.status_code == 200


async def test_list_webhooks_empty():
    _clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/webhooks")
    data = response.json()
    assert data["total"] == 0
    assert data["webhooks"] == []


async def test_list_webhooks_returns_all_registered():
    _clear()
    register_webhook("paper.submitted", "http://example.com/a")
    register_webhook("paper.verified", "http://example.com/b")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/webhooks")
    data = response.json()
    assert data["total"] == 2
    urls = {w["url"] for w in data["webhooks"]}
    assert urls == {"http://example.com/a", "http://example.com/b"}


async def test_list_webhooks_filters_by_event_type():
    _clear()
    register_webhook("paper.submitted", "http://example.com/a")
    register_webhook("paper.verified", "http://example.com/b")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/webhooks?event_type=paper.submitted")
    data = response.json()
    assert data["total"] == 1
    assert data["webhooks"][0]["event_type"] == "paper.submitted"


async def test_list_webhooks_response_shape():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook", secret="s3cr3t")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/webhooks")
    item = response.json()["webhooks"][0]
    assert "event_type" in item
    assert "url" in item
    assert "secret" in item


# ── DELETE /webhooks/{event_type}/{url} ─────────────────────────────────────────


async def test_delete_webhook_returns_200():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete("/webhooks/paper.submitted/http://example.com/hook")
    assert response.status_code == 200
    data = response.json()
    assert data["unregistered"] is True
    assert data["event_type"] == "paper.submitted"


async def test_delete_webhook_actually_removes():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await client.delete("/webhooks/paper.submitted/http://example.com/hook")
    assert "paper.submitted" not in _webhooks


async def test_delete_webhook_404_for_unknown():
    _clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete(
            "/webhooks/paper.submitted/http://example.com/nonexistent"
        )
    assert response.status_code == 404


async def test_delete_webhook_404_for_unknown_event_type():
    _clear()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete(
            "/webhooks/nonexistent.event/http://example.com/hook"
        )
    assert response.status_code == 404
