import logging
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/claims", tags=["claims"])

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_SOURCE_TYPES = {"arxiv", "doi", "url", "agent"}

# Shared SELECT — canonical claim row + live source_count.
_CLAIM_SELECT = """
    SELECT c.id, c.text, c.claim_type, c.confidence, c.tags, c.status,
           c.graphiti_node_uuid, c.supersedes_id, c.created_at, c.updated_at,
           (SELECT COUNT(*) FROM claim_sources cs WHERE cs.claim_id = c.id) AS source_count
    FROM claims c
"""


class ClaimSubmission(BaseModel):
    text: str
    source_url: str
    source_type: str = "url"
    source_title: Optional[str] = None
    claim_type: str
    constitutional: bool = False
    supersedes_id: Optional[str] = None


class ClaimResponse(BaseModel):
    id: str
    text: str
    claim_type: str
    confidence: float
    tags: list[str]
    status: str
    graphiti_node_uuid: Optional[str]
    supersedes_id: Optional[str]
    source_count: int
    created_at: str
    updated_at: str


def _row_to_claim(row) -> ClaimResponse:
    return ClaimResponse(
        id=str(row[0]),
        text=row[1],
        claim_type=row[2],
        confidence=row[3],
        tags=list(row[4]) if row[4] else [],
        status=row[5],
        graphiti_node_uuid=row[6],
        supersedes_id=str(row[7]) if row[7] else None,
        source_count=int(row[10]),
        created_at=row[8].isoformat(),
        updated_at=row[9].isoformat(),
    )


async def _get_or_create_source(conn, url, source_type, title) -> str:
    result = await conn.execute(
        """
        INSERT INTO sources (url, source_type, title) VALUES (%s, %s, %s)
        ON CONFLICT (url) DO UPDATE SET source_type = EXCLUDED.source_type
        RETURNING id
        """,
        (url, source_type, title),
    )
    return str((await result.fetchone())[0])


@router.post("", status_code=201, response_model=ClaimResponse)
async def submit_claim(claim: ClaimSubmission):
    # TODO: auth — contributor role required; admin required when constitutional (M3)
    if claim.claim_type not in _VALID_TYPES:
        raise HTTPException(422, f"claim_type must be one of {sorted(_VALID_TYPES)}")
    if claim.source_type not in _VALID_SOURCE_TYPES:
        raise HTTPException(
            422, f"source_type must be one of {sorted(_VALID_SOURCE_TYPES)}"
        )

    confidence = get_initial_confidence_for_claim(claim.claim_type)
    tags = ["preliminary"] + (["constitutional"] if claim.constitutional else [])

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            source_id = await _get_or_create_source(
                conn, claim.source_url, claim.source_type, claim.source_title
            )
            result = await conn.execute(
                """
                INSERT INTO claims (text, claim_type, confidence, tags, supersedes_id)
                VALUES (%s, %s, %s, %s, %s) RETURNING id
                """,
                (claim.text, claim.claim_type, confidence, tags, claim.supersedes_id),
            )
            claim_id = str((await result.fetchone())[0])
            await conn.execute(
                "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s, %s, %s)",
                (claim_id, source_id, claim.text),
            )
            await conn.execute(
                "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s)",
                (claim_id, f"resolve new claim: {claim.text[:80]}"),
            )
            await conn.commit()

            result = await conn.execute(_CLAIM_SELECT + " WHERE c.id = %s", (claim_id,))
            row = await result.fetchone()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("submit_claim failed: %s", e)
        raise HTTPException(500, "Failed to store claim")

    try:
        from backend.events import emit

        await emit("claim.created", {"claim_id": claim_id, "source_id": source_id})
    except Exception:
        pass

    return _row_to_claim(row)
