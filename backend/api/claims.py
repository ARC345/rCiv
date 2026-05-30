import logging
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from backend.db.postgres import get_pool
from backend.constants import PAPERS_DEFAULT_LIMIT

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/claims", tags=["claims"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ClaimResponse(BaseModel):
    id: str
    paper_id: str
    text: str
    claim_type: str
    confidence_score: float
    status: str
    graphiti_node_uuid: Optional[str]
    created_at: str
    updated_at: str


class ClaimSubmission(BaseModel):
    paper_id: str
    text: str
    claim_type: str
    confidence_score: Optional[float] = None


class ClaimEvaluateRequest(BaseModel):
    """Agent/Court evaluation of a claim to update its confidence score."""
    stance: str = "supports"  # supports | contradicts | qualifies
    weight: float = 0.5  # 0.0 to 1.0
    source_id: str = "agent"


class ClaimEvaluateResponse(BaseModel):
    claim_id: str
    stance: str
    weight: float
    previous_score: float
    new_score: float
    new_status: str
    paper_id: str
    paper_confidence: float


class ClaimListResponse(BaseModel):
    items: list[ClaimResponse]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _row_to_claim(row) -> ClaimResponse:
    return ClaimResponse(
        id=str(row[0]),
        paper_id=str(row[1]),
        text=row[2],
        claim_type=row[3],
        confidence_score=row[4],
        status=row[5],
        graphiti_node_uuid=row[6],
        created_at=row[7].isoformat(),
        updated_at=row[8].isoformat(),
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=ClaimListResponse)
async def list_claims(
    paper_id: Optional[str] = Query(None),
    claim_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    min_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(PAPERS_DEFAULT_LIMIT, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    filters = []
    params: list = []

    if paper_id:
        filters.append("paper_id = %s")
        params.append(paper_id)
    if claim_type:
        filters.append("claim_type = %s")
        params.append(claim_type)
    if status:
        filters.append("status = %s")
        params.append(status)
    if min_score is not None:
        filters.append("confidence_score >= %s")
        params.append(min_score)
    if max_score is not None:
        filters.append("confidence_score <= %s")
        params.append(max_score)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            count_result = await conn.execute(
                f"SELECT COUNT(*) FROM claims {where}", params
            )
            total = (await count_result.fetchone())[0]

            rows_result = await conn.execute(
                f"""
                SELECT id, paper_id, text, claim_type, confidence_score,
                       status, graphiti_node_uuid, created_at, updated_at
                FROM claims {where}
                ORDER BY confidence_score DESC, created_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = await rows_result.fetchall()
    except Exception as e:
        logger.error(f"Failed to list claims: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch claims")

    return ClaimListResponse(
        items=[_row_to_claim(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{claim_id}", response_model=ClaimResponse)
async def get_claim(claim_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, paper_id, text, claim_type, confidence_score,
                       status, graphiti_node_uuid, created_at, updated_at
                FROM claims WHERE id = %s
                """,
                (claim_id,),
            )
            row = await result.fetchone()
    except Exception as e:
        logger.error(f"Failed to fetch claim {claim_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch claim")

    if row is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    return _row_to_claim(row)


@router.post("", status_code=201, response_model=ClaimResponse)
async def submit_claim(claim: ClaimSubmission):
    # TODO: auth — contributor role required
    valid_types = {"empirical", "methodological", "conceptual", "boundary"}
    if claim.claim_type not in valid_types:
        raise HTTPException(
            status_code=422,
            detail=f"claim_type must be one of {sorted(valid_types)}",
        )

    from backend.scoring.confidence import get_initial_confidence_for_claim

    score = (
        claim.confidence_score
        if claim.confidence_score is not None
        else get_initial_confidence_for_claim(claim.claim_type)
    )

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            # Verify paper exists
            check = await conn.execute(
                "SELECT id FROM papers WHERE id = %s", (claim.paper_id,)
            )
            if await check.fetchone() is None:
                raise HTTPException(status_code=404, detail="Paper not found")

            result = await conn.execute(
                """
                INSERT INTO claims (paper_id, text, claim_type, confidence_score)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (paper_id, text) DO UPDATE
                    SET updated_at = NOW()
                RETURNING id, paper_id, text, claim_type, confidence_score,
                          status, graphiti_node_uuid, created_at, updated_at
                """,
                (claim.paper_id, claim.text, claim.claim_type, score),
            )
            row = await result.fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to insert claim: {e}")
        raise HTTPException(status_code=500, detail="Failed to store claim")

    return _row_to_claim(row)


# ---------------------------------------------------------------------------
# POST /claims/{claim_id}/evaluate
# ---------------------------------------------------------------------------


def _validate_stance(stance: str) -> None:
    valid = {"supports", "contradicts", "qualifies"}
    if stance not in valid:
        raise HTTPException(
            status_code=422,
            detail=f"stance must be one of {sorted(valid)}",
        )


@router.post("/{claim_id}/evaluate", response_model=ClaimEvaluateResponse)
async def evaluate_claim(claim_id: str, req: ClaimEvaluateRequest):
    """
    Apply an agent or Court verdict to a claim.
    Updates claim confidence, derives status, and recomputes parent paper confidence.
    This is the endpoint the Court calls to record rulings (Issue #34).
    """
    _validate_stance(req.stance)
    if not 0.0 <= req.weight <= 1.0:
        raise HTTPException(
            status_code=422, detail="weight must be between 0.0 and 1.0"
        )

    from backend.scoring.confidence import (
        derive_and_persist_paper_confidence,
        update_claim_confidence,
    )

    try:
        # Get the claim's current score so we can report it
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                "SELECT confidence_score, paper_id FROM claims WHERE id = %s",
                (claim_id,),
            )
            row = await result.fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Claim not found")

        previous_score = float(row[0])
        paper_id = str(row[1])

        # Update claim confidence — this also updates status internally
        new_score = await update_claim_confidence(
            claim_id=claim_id,
            stance=req.stance,
            weight=req.weight,
            source_id=req.source_id,
        )

        # Get the updated status
        async with pool.connection() as conn:
            result = await conn.execute(
                "SELECT status FROM claims WHERE id = %s", (claim_id,)
            )
            status_row = await result.fetchone()
        new_status = status_row[0] if status_row else "unknown"

        # Recompute parent paper confidence
        paper_confidence = await derive_and_persist_paper_confidence(paper_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to evaluate claim {claim_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to evaluate claim")

    return ClaimEvaluateResponse(
        claim_id=claim_id,
        stance=req.stance,
        weight=req.weight,
        previous_score=previous_score,
        new_score=new_score,
        new_status=new_status,
        paper_id=paper_id,
        paper_confidence=paper_confidence,
    )
