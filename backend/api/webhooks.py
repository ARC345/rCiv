import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_role
from backend.db.postgres import get_pool
from backend.events import (
    EVENT_TYPES,
    UnsafeURLError,
    register_webhook,
    resolve_target,
)

router = APIRouter(
    prefix="/webhooks", tags=["webhooks"], dependencies=[Depends(require_role("admin"))]
)


class WebhookRegistration(BaseModel):
    event_type: str
    url: str = Field(max_length=2000)
    secret: str | None = Field(default=None, min_length=16, max_length=200)


class WebhookResponse(BaseModel):
    id: str
    event_type: str
    url: str
    registered: bool
    secret: str  # shown once; the server makes one if the caller gives none


class WebhookInfo(BaseModel):
    id: str
    event_type: str
    url: str
    created_at: str


@router.post("", status_code=201, response_model=WebhookResponse)
async def register(reg: WebhookRegistration):
    if reg.event_type not in EVENT_TYPES:
        raise HTTPException(422, f"event_type must be one of {sorted(EVENT_TYPES)}")
    try:
        await resolve_target(reg.url)
    except UnsafeURLError as e:
        raise HTTPException(422, str(e))
    secret = reg.secret or secrets.token_urlsafe(32)
    webhook_id = await register_webhook(reg.event_type, reg.url, secret)
    return WebhookResponse(
        id=webhook_id,
        event_type=reg.event_type,
        url=reg.url,
        registered=True,
        secret=secret,
    )


@router.get("", response_model=list[WebhookInfo])
async def list_webhooks():
    pool = await get_pool()
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT id, event_type, url, created_at FROM webhooks ORDER BY created_at"
            )
        ).fetchall()
    return [
        WebhookInfo(
            id=str(r[0]), event_type=r[1], url=r[2], created_at=r[3].isoformat()
        )
        for r in rows
    ]


@router.delete("/{webhook_id}", status_code=204)
async def delete_webhook(webhook_id: UUID):
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("DELETE FROM webhooks WHERE id=%s", (webhook_id,))
    if result.rowcount == 0:
        raise HTTPException(404, "Webhook not found")
