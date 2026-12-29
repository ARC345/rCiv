"""API key authentication and roles. These tests use the real auth dependency."""

import pytest
from httpx import ASGITransport, AsyncClient

from backend.auth import create_api_key, hash_key
from backend.db.postgres import get_pool
from backend.main import app

pytestmark = pytest.mark.real_auth

CLAIM = {
    "text": "Auth test claim",
    "source_url": "https://arxiv.org/abs/auth-1",
    "source_type": "arxiv",
    "claim_type": "empirical",
}
MISSING = "00000000-0000-0000-0000-000000000000"

# (method, path, body, lowest role that may call it)
PROTECTED = [
    ("GET", "/claims", None, "viewer"),
    ("GET", f"/claims/{MISSING}", None, "viewer"),
    ("GET", "/sources?url=x", None, "viewer"),
    ("GET", f"/sources/{MISSING}", None, "viewer"),
    ("GET", "/stats", None, "viewer"),
    ("POST", "/query", {}, "viewer"),
    ("POST", "/claims", {}, "contributor"),
    ("POST", f"/claims/{MISSING}/challenge", None, "contributor"),
    ("POST", "/webhooks", {}, "admin"),
    ("GET", "/webhooks", None, "admin"),
    ("DELETE", f"/webhooks/{MISSING}", None, "admin"),
    ("POST", "/civilization/agents", {}, "admin"),
    ("GET", "/auth/keys", None, "owner"),
    ("POST", "/auth/keys", {}, "owner"),
    ("DELETE", f"/auth/keys/{MISSING}", None, "owner"),
]
ROLES = ["viewer", "contributor", "admin", "owner"]
PUBLIC_PATHS = {
    "/health",
    "/ready",
    "/dashboard",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
}


@pytest.fixture
async def http(db_available):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def _headers(role, expires_in_days=None):
    _, key = await create_api_key("test", role, expires_in_days)
    return {"Authorization": f"Bearer {key}"}


@pytest.mark.parametrize("method,path,body,role", PROTECTED)
async def test_no_key_is_401(http, method, path, body, role):
    assert (await http.request(method, path, json=body)).status_code == 401


@pytest.mark.parametrize("method,path,body,role", PROTECTED)
async def test_role_boundary(http, method, path, body, role):
    allowed = await http.request(method, path, json=body, headers=await _headers(role))
    assert allowed.status_code not in (401, 403)
    rank = ROLES.index(role)
    if rank:
        lower = await _headers(ROLES[rank - 1])
        denied = await http.request(method, path, json=body, headers=lower)
        assert denied.status_code == 403


async def test_every_route_needs_a_key_unless_public(http):
    """A new route without protection must fail this test."""
    paths = app.openapi()["paths"]
    for path, methods in paths.items():
        if path in PUBLIC_PATHS:
            continue
        url = path
        while "{" in url:
            url = url[: url.index("{")] + MISSING + url[url.index("}") + 1 :]
        for method in methods:
            r = await http.request(method.upper(), url, json={})
            assert r.status_code == 401, f"{method} {path} is open"


async def test_health_is_public(http):
    assert (await http.get("/health")).status_code == 200


async def test_unknown_key_is_401(http):
    r = await http.get("/claims", headers={"Authorization": "Bearer rciv_wrong"})
    assert r.status_code == 401


async def test_expired_key_is_401(http):
    headers = await _headers("owner", expires_in_days=-1)
    assert (await http.get("/claims", headers=headers)).status_code == 401


@pytest.mark.parametrize(
    "extra", [{"constitutional": True}, {"supersedes_id": MISSING}]
)
async def test_constitutional_and_amendment_need_admin(http, extra):
    headers = await _headers("contributor")
    r = await http.post("/claims", json={**CLAIM, **extra}, headers=headers)
    assert r.status_code == 403


async def test_admin_can_submit_constitutional(http):
    r = await http.post(
        "/claims",
        json={**CLAIM, "constitutional": True},
        headers=await _headers("admin"),
    )
    assert r.status_code == 201


async def test_key_lifecycle(http):
    owner = await _headers("owner")
    made = await http.post(
        "/auth/keys", json={"agent_platform": "lab-1", "role": "viewer"}, headers=owner
    )
    assert made.status_code == 201
    key, key_id = made.json()["key"], made.json()["id"]

    listed = await http.get("/auth/keys", headers=owner)
    assert key_id in [k["id"] for k in listed.json()]
    assert key not in listed.text and hash_key(key) not in listed.text

    used = {"Authorization": f"Bearer {key}"}
    assert (await http.get("/claims", headers=used)).status_code == 200
    assert (await http.delete(f"/auth/keys/{key_id}", headers=owner)).status_code == 204
    assert (await http.get("/claims", headers=used)).status_code == 401
    assert (await http.delete(f"/auth/keys/{key_id}", headers=owner)).status_code == 404


async def test_plain_key_is_not_stored(http):
    key_id, key = await create_api_key("test", "viewer")
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT key_hash FROM api_keys WHERE id=%s", (key_id,))
        ).fetchone()
    assert row[0] == hash_key(key) and key not in row[0]
