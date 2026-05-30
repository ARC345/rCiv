import asyncio
from unittest.mock import AsyncMock, patch

from backend.events import _webhooks, emit, list_webhooks, register_webhook, unregister_webhook


def _clear():
    _webhooks.clear()


async def test_register_webhook():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    assert "paper.submitted" in _webhooks
    assert any(
        w["url"] == "http://example.com/hook" for w in _webhooks["paper.submitted"]
    )


async def test_register_webhook_with_secret():
    _clear()
    register_webhook("paper.verified", "http://example.com/hook", secret="s3cr3t")
    assert _webhooks["paper.verified"][0]["secret"] == "s3cr3t"


async def test_emit_delivers_to_registered_url():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.submitted", {"paper_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_delivers_to_wildcard():
    _clear()
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.verified", {"paper_id": "123"})
        await asyncio.sleep(0)
    mock_deliver.assert_called_once()


async def test_emit_no_registered_webhook_does_not_raise():
    _clear()
    await emit("paper.retracted", {"paper_id": "123"})


async def test_emit_specific_and_wildcard_both_called():
    _clear()
    register_webhook("paper.submitted", "http://example.com/specific")
    register_webhook("*", "http://example.com/all")
    with patch("backend.events._deliver", new=AsyncMock()) as mock_deliver:
        await emit("paper.submitted", {"paper_id": "123"})
        await asyncio.sleep(0)
    assert mock_deliver.call_count == 2


# ── list_webhooks ────────────────────────────────────────────────────────────────


async def test_list_webhooks_empty():
    _clear()
    result = list_webhooks()
    assert result == {}


async def test_list_webhooks_returns_all():
    _clear()
    register_webhook("paper.submitted", "http://example.com/a")
    register_webhook("paper.verified", "http://example.com/b")
    result = list_webhooks()
    assert "paper.submitted" in result
    assert "paper.verified" in result
    assert len(result["paper.submitted"]) == 1
    assert len(result["paper.verified"]) == 1


async def test_list_webhooks_does_not_leak_reference():
    """list_webhooks returns a copy — mutations to result don't affect _webhooks."""
    _clear()
    register_webhook("paper.submitted", "http://example.com/a")
    result = list_webhooks()
    result.clear()
    assert "paper.submitted" in _webhooks


# ── unregister_webhook ───────────────────────────────────────────────────────────


async def test_unregister_webhook_removes_entry():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    assert unregister_webhook("paper.submitted", "http://example.com/hook") is True
    assert "paper.submitted" not in _webhooks


async def test_unregister_webhook_returns_false_if_not_found():
    _clear()
    assert unregister_webhook("paper.submitted", "http://example.com/nonexistent") is False


async def test_unregister_webhook_returns_false_if_event_type_missing():
    _clear()
    assert unregister_webhook("nonexistent.event", "http://example.com/hook") is False


async def test_unregister_webhook_removes_only_matching_url():
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook1")
    register_webhook("paper.submitted", "http://example.com/hook2")
    unregister_webhook("paper.submitted", "http://example.com/hook1")
    remaining = _webhooks["paper.submitted"]
    assert len(remaining) == 1
    assert remaining[0]["url"] == "http://example.com/hook2"


async def test_unregister_webhook_cleans_up_empty_event_type():
    """After removing the last entry, the event_type key is removed."""
    _clear()
    register_webhook("paper.submitted", "http://example.com/hook")
    unregister_webhook("paper.submitted", "http://example.com/hook")
    assert "paper.submitted" not in _webhooks
