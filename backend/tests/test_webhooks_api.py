import pytest
from httpx import ASGITransport, AsyncClient

from backend.db.postgres import get_pool
from backend.main import app

HOOK = {"event_type": "claim.created", "url": "https://1.1.1.1/hook"}


@pytest.fixture
async def http(db_available):
    pool = await get_pool()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM webhooks")


async def test_webhook_lifecycle(http):
    made = await http.post("/webhooks", json=HOOK)
    assert made.status_code == 201
    d = made.json()
    assert d["registered"] is True and d["event_type"] == "claim.created"
    assert len(d["secret"]) >= 32

    listed = await http.get("/webhooks")
    assert [w["id"] for w in listed.json()] == [d["id"]]
    assert d["secret"] not in listed.text

    assert (await http.delete(f"/webhooks/{d['id']}")).status_code == 204
    assert (await http.get("/webhooks")).json() == []
    assert (await http.delete(f"/webhooks/{d['id']}")).status_code == 404


async def test_second_registration_replaces_the_secret(http):
    for secret in ("first-secret-value", "second-secret-value"):
        r = await http.post("/webhooks", json={**HOOK, "secret": secret})
        assert r.json()["secret"] == secret
    assert len((await http.get("/webhooks")).json()) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"event_type": "claim.created"},
        {"url": HOOK["url"]},
        {**HOOK, "event_type": "claim.unknown"},
        {**HOOK, "url": "https://127.0.0.1/hook"},
        {**HOOK, "url": "http://1.1.1.1/hook"},
        {**HOOK, "secret": "short"},
    ],
)
async def test_invalid_registration_is_422(http, body):
    assert (await http.post("/webhooks", json=body)).status_code == 422
