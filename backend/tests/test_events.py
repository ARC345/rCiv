import asyncio
from unittest.mock import AsyncMock, patch

from backend.events import _webhooks, emit, register_webhook


async def test_register_webhook():
    _webhooks.clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    assert "paper.submitted" in _webhooks
    assert any(
        w["url"] == "http://example.com/hook" for w in _webhooks["paper.submitted"]
    )


async def test_register_webhook_with_secret():
    _webhooks.clear()
    register_webhook("paper.verified", "http://example.com/hook", secret="s3cr3t")
    assert _webhooks["paper.verified"][0]["secret"] == "s3cr3t"


async def test_emit_delivers_to_registered_url():
    _webhooks.clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.submitted", {"paper_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_delivers_to_wildcard():
    _webhooks.clear()
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.verified", {"paper_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_no_registered_webhook_does_not_raise():
    _webhooks.clear()
    await emit("paper.retracted", {"paper_id": "123"})


async def test_emit_specific_and_wildcard_both_called():
    _webhooks.clear()
    register_webhook("paper.submitted", "http://example.com/specific")
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.submitted", {"paper_id": "123"})
        await asyncio.sleep(0)
    assert mock_deliver.call_count == 2
