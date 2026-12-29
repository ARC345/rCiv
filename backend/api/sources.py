import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from backend.auth import require_role
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/sources", tags=["sources"], dependencies=[Depends(require_role("viewer"))]
)


class SourceResponse(BaseModel):
    id: str
    url: str
    source_type: str
    title: str | None
    claim_count: int
    created_at: str


_SOURCE_SELECT = """
    SELECT s.id, s.url, s.source_type, s.title, s.created_at,
           (SELECT COUNT(*) FROM claim_sources cs WHERE cs.source_id = s.id) AS claim_count
    FROM sources s
"""


def _row_to_source(row) -> SourceResponse:
    return SourceResponse(
        id=str(row[0]),
        url=row[1],
        source_type=row[2],
        title=row[3],
        created_at=row[4].isoformat(),
        claim_count=int(row[5]),
    )


@router.get("", response_model=SourceResponse)
async def lookup_source(url: str = Query(..., min_length=1)):
    """Look up a source by exact URL — used by the M2 ingester for idempotency."""
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(_SOURCE_SELECT + " WHERE s.url = %s", (url,))
            ).fetchone()
    except Exception as e:
        logger.error("lookup_source %s failed: %s", url, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return _row_to_source(row)


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(source_id: UUID):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(_SOURCE_SELECT + " WHERE s.id = %s", (source_id,))
            ).fetchone()
    except Exception as e:
        logger.error("get_source %s failed: %s", source_id, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return _row_to_source(row)
