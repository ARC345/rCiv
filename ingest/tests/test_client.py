import json

import httpx

from ingest.client import PlatformClient


def _client_with(handler):
    return PlatformClient(
        base_url="http://test", transport=httpx.MockTransport(handler)
    )


async def test_health_ok():
    c = _client_with(lambda req: httpx.Response(200, json={"status": "ok"}))
    assert await c.health() is True
    await c.aclose()


async def test_health_down():
    def handler(req):
        raise httpx.ConnectError("refused")

    c = _client_with(handler)
    assert await c.health() is False
    await c.aclose()


async def test_source_already_seeded_true():
    c = _client_with(
        lambda req: httpx.Response(200, json={"claim_count": 3, "url": "u"})
    )
    assert await c.source_already_seeded("https://arxiv.org/abs/1") is True
    await c.aclose()


async def test_source_not_found_means_not_seeded():
    c = _client_with(lambda req: httpx.Response(404))
    assert await c.source_already_seeded("https://arxiv.org/abs/2") is False
    await c.aclose()


async def test_source_zero_claims_means_not_seeded():
    c = _client_with(lambda req: httpx.Response(200, json={"claim_count": 0}))
    assert await c.source_already_seeded("https://arxiv.org/abs/3") is False
    await c.aclose()


async def test_submit_claim_payload_and_success():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(201, json={"id": "x"})

    c = _client_with(handler)
    ok = await c.submit_claim(
        text="T",
        claim_type="empirical",
        source_url="https://arxiv.org/abs/4",
        source_title="Paper",
    )
    assert ok is True
    assert seen["path"] == "/claims"
    assert seen["body"] == {
        "text": "T",
        "claim_type": "empirical",
        "source_url": "https://arxiv.org/abs/4",
        "source_type": "arxiv",
        "source_title": "Paper",
    }
    await c.aclose()


async def test_submit_claim_failure_returns_false():
    c = _client_with(lambda req: httpx.Response(500))
    ok = await c.submit_claim(
        text="T", claim_type="empirical", source_url="u", source_title=None
    )
    assert ok is False
    await c.aclose()


async def test_sends_api_key():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(404)

    c = PlatformClient(
        base_url="http://test", transport=httpx.MockTransport(handler), api_key="k1"
    )
    await c.source_already_seeded("https://arxiv.org/abs/1")
    assert seen["auth"] == "Bearer k1"
    await c.aclose()
