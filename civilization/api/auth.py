import secrets

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from civilization import config

_bearer = HTTPBearer(auto_error=False, description="Civilization API key")


async def require_key(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    """Agent lifecycle calls need CIV_API_KEY. With no key configured, reject all calls."""
    if not config.CIV_API_KEY:
        raise HTTPException(503, "CIV_API_KEY is not configured")
    supplied = credentials.credentials if credentials else ""
    if not secrets.compare_digest(supplied.encode(), config.CIV_API_KEY.encode()):
        raise HTTPException(
            401, "Missing or invalid API key", headers={"WWW-Authenticate": "Bearer"}
        )
