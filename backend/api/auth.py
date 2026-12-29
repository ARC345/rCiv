import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import Role, create_api_key, require_role
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/auth/keys", tags=["auth"], dependencies=[Depends(require_role("owner"))]
)


class KeyRequest(BaseModel):
    agent_platform: str = Field(min_length=1, max_length=200)
    role: Role = "viewer"
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class KeyCreated(BaseModel):
    id: str
    key: str  # shown once


class KeyInfo(BaseModel):
    id: str
    agent_platform: str
    role: Role
    expires_at: str | None
    created_at: str


@router.post("", status_code=201, response_model=KeyCreated)
async def issue_key(request: KeyRequest):
    key_id, key = await create_api_key(
        request.agent_platform, request.role, request.expires_in_days
    )
    logger.info("API key %s issued (role=%s)", key_id, request.role)
    return KeyCreated(id=key_id, key=key)


@router.get("", response_model=list[KeyInfo])
async def list_keys():
    pool = await get_pool()
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT id, agent_platform, role, expires_at, created_at "
                "FROM api_keys ORDER BY created_at"
            )
        ).fetchall()
    return [
        KeyInfo(
            id=str(r[0]),
            agent_platform=r[1],
            role=r[2],
            expires_at=r[3].isoformat() if r[3] else None,
            created_at=r[4].isoformat(),
        )
        for r in rows
    ]


@router.delete("/{key_id}", status_code=204)
async def revoke_key(key_id: UUID):
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("DELETE FROM api_keys WHERE id=%s", (key_id,))
    if result.rowcount == 0:
        raise HTTPException(404, "Key not found")
    logger.info("API key %s revoked", key_id)
