import asyncio
from unittest.mock import AsyncMock, patch
from backend.events import _webhooks, emit, register_webhook


async def test_register_webhook():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/hook")
    assert "claim.created" in _webhooks


async def test_register_with_secret():
    _webhooks.clear()
    register_webhook("claim.merged", "http://example.com/hook", secret="s3cr3t")
    assert _webhooks["claim.merged"][0]["secret"] == "s3cr3t"


async def test_emit_delivers_to_registered():
    _webhooks.clear()
    register_webhook("claim.resolved", "http://example.com/hook")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.resolved", {"claim_id": "1"})
        await asyncio.sleep(0)
    deliver.assert_called_once()


async def test_emit_wildcard():
    _webhooks.clear()
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.conflict_detected", {"claim_id": "1"})
        await asyncio.sleep(0)
    deliver.assert_called_once()


async def test_emit_no_webhook_no_raise():
    _webhooks.clear()
    await emit("claim.superseded", {"claim_id": "1"})


async def test_emit_specific_and_wildcard():
    _webhooks.clear()
    register_webhook("claim.created", "http://example.com/specific")
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as deliver:
        await emit("claim.created", {"claim_id": "1"})
        await asyncio.sleep(0)
    assert deliver.call_count == 2
