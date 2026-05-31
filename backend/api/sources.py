import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/sources", tags=["sources"])


class SourceResponse(BaseModel):
    id: str
    url: str
    source_type: str
    title: str | None
    claim_count: int
    created_at: str


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(source_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(
                    """
                SELECT s.id, s.url, s.source_type, s.title, s.created_at,
                       (SELECT COUNT(*) FROM claim_sources cs WHERE cs.source_id = s.id) AS claim_count
                FROM sources s WHERE s.id = %s
                """,
                    (source_id,),
                )
            ).fetchone()
    except Exception as e:
        logger.error("get_source %s failed: %s", source_id, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return SourceResponse(
        id=str(row[0]),
        url=row[1],
        source_type=row[2],
        title=row[3],
        created_at=row[4].isoformat(),
        claim_count=int(row[5]),
    )
