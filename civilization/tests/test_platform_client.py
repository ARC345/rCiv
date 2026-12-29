import httpx
import pytest
from civilization.platform_client import PlatformClient


def _transport(handler):
    return httpx.MockTransport(handler)


async def test_write_agent_identity_returns_node_uuid():
    def handler(request):
        assert request.url.path == "/civilization/agents"
        return httpx.Response(201, json={"node_uuid": "node-1"})

    c = PlatformClient(transport=_transport(handler))
    uuid = await c.write_agent_identity("a1", "researcher", "cs.AI", "m")
    assert uuid == "node-1"
    await c.aclose()


async def test_write_agent_identity_raises_on_502():
    def handler(request):
        return httpx.Response(502, json={"detail": "graph write failed"})

    c = PlatformClient(transport=_transport(handler))
    with pytest.raises(httpx.HTTPError):
        await c.write_agent_identity("a1", "researcher", "cs.AI", "m")
    await c.aclose()


async def test_retire_agent_identity_posts_to_node_path():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        return httpx.Response(200, json={"node_uuid": "node-1"})

    c = PlatformClient(transport=_transport(handler))
    await c.retire_agent_identity("node-1", legacy_summary="ok")
    assert seen["path"] == "/civilization/agents/node-1/retire"
    await c.aclose()


async def test_sends_api_key():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"node_uuid": "node-1"})

    c = PlatformClient(transport=_transport(handler), api_key="k1")
    await c.retire_agent_identity("node-1")
    assert seen["auth"] == "Bearer k1"
    await c.aclose()
