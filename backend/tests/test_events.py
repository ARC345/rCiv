import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend import events
from backend.config import settings
from backend.db.postgres import get_pool
from backend.events import UnsafeURLError, emit, register_webhook, resolve_target, sign

SECRET = "a-test-secret-value"


@pytest.fixture
async def registry(db_available):
    async def clear():
        pool = await get_pool()
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM webhooks")

    await clear()
    yield
    await clear()


@pytest.fixture
def private_ok(monkeypatch):
    monkeypatch.setattr(settings, "webhook_allow_private", True)


def _dns(*addresses):
    return patch.object(
        asyncio.get_running_loop(),
        "getaddrinfo",
        new=AsyncMock(return_value=[(2, 1, 6, "", (a, 443)) for a in addresses]),
        create=True,
    )


async def _targets(event_type):
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit(event_type, {"claim_id": "1"})
        await asyncio.sleep(0)
    return sorted(call.args[0] for call in deliver.call_args_list)


async def test_emit_matches_specific_and_wildcard(registry):
    await register_webhook("claim.created", "https://example.com/specific", SECRET)
    await register_webhook("*", "https://example.com/all", SECRET)
    assert await _targets("claim.created") == [
        "https://example.com/all",
        "https://example.com/specific",
    ]
    assert await _targets("claim.merged") == ["https://example.com/all"]


async def test_one_delivery_for_each_url(registry):
    for event_type in ("claim.created", "*"):
        await register_webhook(event_type, "https://example.com/hook", SECRET)
    assert await _targets("claim.created") == ["https://example.com/hook"]


async def test_emit_never_raises():
    with patch("backend.events.get_pool", new=AsyncMock(side_effect=OSError("down"))):
        await emit("claim.created", {"claim_id": "1"})


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.18.0.2",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
async def test_internal_address_is_rejected(address):
    with _dns(address), pytest.raises(UnsafeURLError):
        await resolve_target("https://hook.example/x")


async def test_one_internal_address_is_sufficient_to_reject():
    with _dns("93.184.216.34", "10.0.0.5"), pytest.raises(UnsafeURLError):
        await resolve_target("https://hook.example/x")


@pytest.mark.parametrize(
    "url", ["http://1.1.1.1/x", "file:///etc/passwd", "https://u:p@1.1.1.1/", "x", ""]
)
async def test_bad_url_is_rejected(url):
    with pytest.raises(UnsafeURLError):
        await resolve_target(url)


async def test_delivery_connects_to_the_checked_address():
    seen = {}

    async def fake_post(self, url, **kw):
        seen.update(url=str(url), **kw)
        return httpx.Response(200, request=httpx.Request("POST", url))

    with _dns("93.184.216.34"), patch("httpx.AsyncClient.post", new=fake_post):
        await events._deliver("https://hook.example/x", SECRET, "claim.created", {})
    assert seen["url"] == "https://93.184.216.34/x"
    assert seen["headers"]["Host"] == "hook.example"
    assert seen["extensions"] == {"sni_hostname": "hook.example"}


async def test_real_delivery_is_signed_and_retried(private_ok, monkeypatch):
    """A real local HTTP server: the first answer is 500, the second is 200."""
    monkeypatch.setattr(events, "WEBHOOK_RETRY_BASE_SECONDS", 0)
    requests = []

    async def serve(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
        headers = dict(
            line.split(": ", 1) for line in head.split("\r\n")[1:] if ": " in line
        )
        body = await reader.readexactly(int(headers["content-length"]))
        requests.append((headers, body))
        status = b"500 Error" if len(requests) == 1 else b"200 OK"
        writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        await events._deliver(
            f"http://127.0.0.1:{port}/hook", SECRET, "claim.created", {"claim_id": "1"}
        )
    assert len(requests) == 2
    headers, body = requests[1]
    assert headers["x-rciv-signature"] == sign(SECRET, body)
    assert headers["host"] == f"127.0.0.1:{port}"
    assert json.loads(body)["claim_id"] == "1"
    assert requests[0][0]["x-rciv-delivery"] == headers["x-rciv-delivery"]


async def test_delivery_stops_after_the_last_attempt(monkeypatch):
    monkeypatch.setattr(events, "WEBHOOK_RETRY_BASE_SECONDS", 0)
    post = AsyncMock(side_effect=OSError("down"))
    with patch("backend.events._post", new=post):
        await events._deliver("https://hook.example/x", SECRET, "claim.created", {})
    assert post.await_count == events.WEBHOOK_ATTEMPTS
