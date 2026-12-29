from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.auth import require_role
from backend.events import register_webhook

router = APIRouter(
    prefix="/webhooks", tags=["webhooks"], dependencies=[Depends(require_role("admin"))]
)


class WebhookRegistration(BaseModel):
    event_type: str
    url: str
    secret: str = ""


class WebhookResponse(BaseModel):
    event_type: str
    url: str
    registered: bool


@router.post("", status_code=201, response_model=WebhookResponse)
async def register(reg: WebhookRegistration):
    register_webhook(reg.event_type, reg.url, reg.secret)
    return WebhookResponse(event_type=reg.event_type, url=reg.url, registered=True)
