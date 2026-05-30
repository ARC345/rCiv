from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.events import list_webhooks, register_webhook, unregister_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


class WebhookRegistration(BaseModel):
    event_type: str
    url: str
    secret: str = ""


class WebhookResponse(BaseModel):
    event_type: str
    url: str
    registered: bool


class WebhookEntry(BaseModel):
    event_type: str
    url: str
    secret: str


class WebhookListResponse(BaseModel):
    webhooks: list[WebhookEntry]
    total: int


@router.post("", status_code=201, response_model=WebhookResponse)
async def register(reg: WebhookRegistration):
    register_webhook(reg.event_type, reg.url, reg.secret)
    return WebhookResponse(event_type=reg.event_type, url=reg.url, registered=True)


@router.get("", response_model=WebhookListResponse)
async def list_all(event_type: Optional[str] = None):
    """List all registered webhooks, optionally filtered by event_type."""
    all_hooks = list_webhooks()
    entries = []
    for et, hooks in all_hooks.items():
        if event_type and et != event_type:
            continue
        for hook in hooks:
            entries.append(
                WebhookEntry(event_type=et, url=hook["url"], secret=hook.get("secret", ""))
            )
    return WebhookListResponse(webhooks=entries, total=len(entries))


@router.delete("/{event_type}/{url:path}", status_code=200)
async def unregister(event_type: str, url: str):
    """Unregister a webhook by event_type and URL."""
    removed = unregister_webhook(event_type, url)
    if not removed:
        raise HTTPException(
            status_code=404,
            detail=f"No webhook found for event_type='{event_type}' and url='{url}'",
        )
    return {"event_type": event_type, "url": url, "unregistered": True}
