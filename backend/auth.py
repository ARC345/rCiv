"""API key authentication and role checks.

A key is a 256-bit random token, so a plain SHA-256 digest is sufficient: there is no
low-entropy password to protect, and a digest permits an indexed lookup. The database
stores only the digest.
"""

import hashlib
import logging
import secrets
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)

Role = Literal["viewer", "contributor", "admin", "owner"]
_RANK = {"viewer": 0, "contributor": 1, "admin": 2, "owner": 3}

_bearer = HTTPBearer(auto_error=False, description="Platform API key")


@dataclass(frozen=True)
class Principal:
    key_id: str
    agent_platform: str
    role: Role

    def has_role(self, role: Role) -> bool:
        return _RANK[self.role] >= _RANK[role]


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def create_api_key(
    agent_platform: str, role: Role, expires_in_days: int | None = None
) -> tuple[str, str]:
    """Create a key. Returns (id, plain key). The plain key is not available again."""
    key = f"rciv_{secrets.token_urlsafe(32)}"
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO api_keys (key_hash, agent_platform, role, expires_at) "
                "VALUES (%s, %s, %s, NOW() + make_interval(days => %s::int)) RETURNING id",
                (hash_key(key), agent_platform, role, expires_in_days),
            )
        ).fetchone()
    return str(row[0]), key


async def get_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    row = None
    if credentials is not None:
        try:
            pool = await get_pool()
            async with pool.connection() as conn:
                row = await (
                    await conn.execute(
                        "SELECT id, agent_platform, role FROM api_keys WHERE key_hash=%s "
                        "AND (expires_at IS NULL OR expires_at > NOW())",
                        (hash_key(credentials.credentials),),
                    )
                ).fetchone()
        except Exception as e:
            logger.error("API key lookup failed: %s", e)
            raise HTTPException(503, "Authentication unavailable")
    if row is None:
        raise HTTPException(
            401, "Missing or invalid API key", headers={"WWW-Authenticate": "Bearer"}
        )
    return Principal(str(row[0]), row[1], row[2])


def require_role(role: Role):
    """Dependency: the caller must have `role` or a higher role."""

    async def check(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has_role(role):
            raise HTTPException(403, f"This operation requires the {role} role")
        return principal

    return check
