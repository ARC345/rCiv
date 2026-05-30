import asyncio
import logging

import httpx

from backend.constants import WEBHOOK_TIMEOUT

logger = logging.getLogger(__name__)

# event_type → list of {"url": str, "secret": str}
_webhooks: dict[str, list[dict]] = {}


def register_webhook(event_type: str, url: str, secret: str = "") -> None:
    """Register a URL for event_type. Use '*' to receive all events."""
    _webhooks.setdefault(event_type, []).append({"url": url, "secret": secret})


def list_webhooks() -> dict[str, list[dict]]:
    """Return all registered webhooks grouped by event_type."""
    return dict(_webhooks)


def unregister_webhook(event_type: str, url: str) -> bool:
    """Remove a webhook registration. Returns True if removed, False if not found."""
    hooks = _webhooks.get(event_type)
    if hooks is None:
        return False
    before = len(hooks)
    _webhooks[event_type] = [h for h in hooks if h["url"] != url]
    if not _webhooks[event_type]:
        del _webhooks[event_type]
    return len(_webhooks.get(event_type, [])) < before


async def emit(event_type: str, payload: dict) -> None:
    """Emit an event to all matching webhooks (fire-and-forget)."""
    targets = list(_webhooks.get(event_type, []))
    targets += [w for w in _webhooks.get("*", []) if w not in targets]
    for webhook in targets:
        asyncio.create_task(_deliver(webhook["url"], event_type, payload))


async def _deliver(url: str, event_type: str, payload: dict) -> None:
    try:
        async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT) as client:
            await client.post(url, json={"event": event_type, **payload})
    except Exception as exc:
        logger.warning("Webhook delivery failed to %s: %s", url, exc)
