import logging
from typing import Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import ForeignKeyViolation
from pydantic import BaseModel, Field
from backend.auth import Principal, require_role
from backend.constants import (
    CLAIM_MAX_LENGTH,
    CLAIMS_DEFAULT_LIMIT,
    TITLE_MAX_LENGTH,
    URL_MAX_LENGTH,
)
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/claims", tags=["claims"], dependencies=[Depends(require_role("viewer"))]
)

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_SOURCE_TYPES = {"arxiv", "doi", "url", "agent"}
_VALID_STATUS = {"pending", "resolved", "merged"}

# Shared SELECT — canonical claim row + live source_count.
_CLAIM_SELECT = """
    SELECT c.id, c.text, c.claim_type, c.confidence, c.tags, c.status,
           c.graphiti_node_uuid, c.supersedes_id, c.created_at, c.updated_at,
           (SELECT COUNT(*) FROM claim_sources cs WHERE cs.claim_id = c.id) AS source_count
    FROM claims c
"""


class ClaimSubmission(BaseModel):
    text: str = Field(min_length=1, max_length=CLAIM_MAX_LENGTH)
    source_url: str = Field(min_length=1, max_length=URL_MAX_LENGTH)
    source_type: str = "url"
    source_title: Optional[str] = Field(default=None, max_length=TITLE_MAX_LENGTH)
    claim_type: str
    constitutional: bool = False
    supersedes_id: Optional[UUID] = None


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
async def submit_claim(
    claim: ClaimSubmission,
    principal: Principal = Depends(require_role("contributor")),
):
    if (claim.constitutional or claim.supersedes_id) and not principal.has_role(
        "admin"
    ):
        raise HTTPException(
            403, "Constitutional claims and amendments require the admin role"
        )
    if claim.claim_type not in _VALID_TYPES:
        raise HTTPException(422, f"claim_type must be one of {sorted(_VALID_TYPES)}")
    if claim.source_type not in _VALID_SOURCE_TYPES:
        raise HTTPException(
            422, f"source_type must be one of {sorted(_VALID_SOURCE_TYPES)}"
        )

    confidence = get_initial_confidence_for_claim(claim.claim_type)
    tags = ["preliminary"] + (["constitutional"] if claim.constitutional else [])
    if claim.source_type == "arxiv":
        tags.append(
            "arxiv-seed"
        )  # authoritative, server-derived (M2 seed queryability)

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
    except ForeignKeyViolation:
        raise HTTPException(422, "supersedes_id does not name an existing claim")
    except Exception as e:
        logger.error("submit_claim failed: %s", e)
        raise HTTPException(500, "Failed to store claim")

    try:
        from backend.events import emit

        await emit("claim.created", {"claim_id": claim_id, "source_id": source_id})
    except Exception:
        pass

    return _row_to_claim(row)


class ClaimListResponse(BaseModel):
    items: list[ClaimResponse]
    total: int
    limit: int
    offset: int


class SourceRef(BaseModel):
    source_id: str
    url: str
    source_type: str
    submitted_text: str


class ClaimDetail(ClaimResponse):
    sources: list[SourceRef] = []
    merged_from: list[str] = []


class MergedTombstone(BaseModel):
    id: str
    status: str
    merged_into: str
    text: str
    confidence: float
    tags: list[str]


@router.get("", response_model=ClaimListResponse)
async def list_claims(
    claim_type: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    source_id: Optional[UUID] = Query(None),
    source_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    min_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_confidence: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(CLAIMS_DEFAULT_LIMIT, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    if status is not None and status not in _VALID_STATUS:
        raise HTTPException(422, f"status must be one of {sorted(_VALID_STATUS)}")
    filters, params = [], []
    if status:
        filters.append("c.status = %s")
        params.append(status)
    else:
        filters.append("c.status IN ('pending','resolved')")  # hide merged tombstones
    if claim_type:
        filters.append("c.claim_type = %s")
        params.append(claim_type)
    if tag:
        filters.append("%s = ANY(c.tags)")
        params.append(tag)
    if min_confidence is not None:
        filters.append("c.confidence >= %s")
        params.append(min_confidence)
    if max_confidence is not None:
        filters.append("c.confidence <= %s")
        params.append(max_confidence)
    # source filters require EXISTS against claim_sources (and sources for type)
    if source_id:
        filters.append(
            "EXISTS (SELECT 1 FROM claim_sources cs WHERE cs.claim_id = c.id AND cs.source_id = %s)"
        )
        params.append(source_id)
    if source_type:
        filters.append(
            "EXISTS (SELECT 1 FROM claim_sources cs JOIN sources s ON s.id = cs.source_id "
            "WHERE cs.claim_id = c.id AND s.source_type = %s)"
        )
        params.append(source_type)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            cnt = await conn.execute(f"SELECT COUNT(*) FROM claims c {where}", params)
            total = (await cnt.fetchone())[0]
            rows = await conn.execute(
                _CLAIM_SELECT
                + f" {where} ORDER BY c.confidence DESC, c.created_at DESC LIMIT %s OFFSET %s",
                params + [limit, offset],
            )
            items = [_row_to_claim(r) for r in await rows.fetchall()]
    except Exception as e:
        logger.error("list_claims failed: %s", e)
        raise HTTPException(500, "Failed to fetch claims")
    return ClaimListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{claim_id}")
async def get_claim(claim_id: UUID):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(_CLAIM_SELECT + " WHERE c.id = %s", (claim_id,))
            row = await result.fetchone()
            if row is None:
                raise HTTPException(404, "Claim not found")

            if row[5] == "merged":
                m = await conn.execute(
                    "SELECT into_claim_id FROM claim_merges WHERE from_claim_id = %s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (claim_id,),
                )
                into = await m.fetchone()
                return MergedTombstone(
                    id=str(row[0]),
                    status="merged",
                    merged_into=str(into[0]) if into else "",
                    text=row[1],
                    confidence=row[3],
                    tags=list(row[4]) if row[4] else [],
                )

            srcs = await conn.execute(
                """
                SELECT cs.source_id, s.url, s.source_type, cs.submitted_text
                FROM claim_sources cs JOIN sources s ON s.id = cs.source_id
                WHERE cs.claim_id = %s ORDER BY cs.created_at
                """,
                (claim_id,),
            )
            sources = [
                SourceRef(
                    source_id=str(s[0]), url=s[1], source_type=s[2], submitted_text=s[3]
                )
                for s in await srcs.fetchall()
            ]
            mf = await conn.execute(
                "SELECT from_claim_id FROM claim_merges WHERE into_claim_id = %s",
                (claim_id,),
            )
            merged_from = [str(r[0]) for r in await mf.fetchall()]
    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_claim %s failed: %s", claim_id, e)
        raise HTTPException(500, "Failed to fetch claim")

    base = _row_to_claim(row).model_dump()
    return ClaimDetail(**base, sources=sources, merged_from=merged_from)


class ChallengeResponse(BaseModel):
    job_id: str
    claim_id: str  # canonical id actually re-enqueued
    requested_id: str  # the id the caller passed


@router.post(
    "/{claim_id}/challenge",
    response_model=ChallengeResponse,
    dependencies=[Depends(require_role("contributor"))],
)
async def challenge_claim(claim_id: UUID):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT status FROM claims WHERE id = %s", (claim_id,)
                )
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Claim not found")

            target = claim_id
            if row[0] == "merged":  # follow merged_into to the live canonical
                m = await (
                    await conn.execute(
                        "SELECT into_claim_id FROM claim_merges WHERE from_claim_id = %s "
                        "ORDER BY created_at DESC LIMIT 1",
                        (claim_id,),
                    )
                ).fetchone()
                # Invariant: a merged claim always has a claim_merges row (written
                # atomically by the resolve worker). Its absence is data corruption —
                # fail loud rather than silently enqueue a job against a tombstone.
                if not m:
                    raise HTTPException(
                        409, "Claim is merged but has no canonical target"
                    )
                target = str(m[0])

            job = await (
                await conn.execute(
                    "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s) RETURNING id",
                    (target, f"challenge re-resolve for {target}"),
                )
            ).fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("challenge_claim %s failed: %s", claim_id, e)
        raise HTTPException(500, "Failed to enqueue challenge")

    try:
        from backend.events import emit

        await emit(
            "claim.challenged",
            {
                "claim_id": str(target),
                "requested_id": str(claim_id),
                "job_id": str(job[0]),
            },
        )
    except Exception:
        pass
    return ChallengeResponse(
        job_id=str(job[0]), claim_id=str(target), requested_id=str(claim_id)
    )
