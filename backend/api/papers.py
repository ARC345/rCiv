import json
import logging
from datetime import datetime, timezone
from typing import Optional, Any
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from graphiti_core.nodes import EpisodeType
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn, get_pool
from backend.worker import enqueue
from backend.scoring.confidence import VERIFIED_THRESHOLD, DISPUTED_THRESHOLD

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])

# TODO: auth — contributor role for submit/patch, admin/owner for retract


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class PaperSubmission(BaseModel):
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str


class PaperPatch(BaseModel):
    title: Optional[str] = None
    hypothesis: Optional[str] = None
    methodology: Optional[str] = None
    findings: Optional[str] = None
    domain: Optional[str] = None
    patch_note: Optional[str] = None


class PaperResponse(BaseModel):
    id: str
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    status: str
    confidence_score: float
    metadata: dict[str, Any]


class PaperRevisionResponse(BaseModel):
    id: str
    paper_id: str
    revision_number: int
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    confidence_score: float
    status: str
    metadata: dict[str, Any]
    patch_note: Optional[str]
    revised_at: str


class PaperListResponse(BaseModel):
    items: list[PaperResponse]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_to_paper(row) -> PaperResponse:
    return PaperResponse(
        id=str(row[0]),
        title=row[1],
        hypothesis=row[2],
        methodology=row[3],
        findings=row[4],
        domain=row[5],
        status=row[6],
        confidence_score=row[7],
        metadata=row[8] if isinstance(row[8], dict) else json.loads(row[8]),
    )


async def _snapshot_revision(conn, paper_id: str, patch_note: Optional[str] = None) -> None:
    """Save current paper state as a new revision before applying changes."""
    await conn.execute(
        """
        INSERT INTO paper_revisions
            (paper_id, revision_number, title, hypothesis, methodology,
             findings, domain, confidence_score, status, metadata, patch_note)
        SELECT
            id,
            COALESCE(
                (SELECT MAX(revision_number) FROM paper_revisions WHERE paper_id = papers.id),
                0
            ) + 1,
            title, hypothesis, methodology, findings, domain,
            confidence_score, status, metadata, %s
        FROM papers WHERE id = %s
        """,
        (patch_note, paper_id),
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("", status_code=201, response_model=PaperResponse)
async def submit_paper(paper: PaperSubmission):
    # TODO: auth — contributor role required
    try:
        async for conn in get_conn():
            result = await conn.execute(
                """
                INSERT INTO papers (title, hypothesis, methodology, findings, domain)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, title, hypothesis, methodology, findings, domain,
                          status, confidence_score, metadata
                """,
                (paper.title, paper.hypothesis, paper.methodology, paper.findings, paper.domain),
            )
            row = await result.fetchone()
            await conn.commit()
            paper_id = str(row[0])
            response = _row_to_paper(row)
    except Exception as e:
        logger.error(f"Failed to insert paper: {e}")
        raise HTTPException(status_code=500, detail="Failed to store paper")

    try:
        g = await get_graphiti()
        await g.add_episode(
            name=paper.title,
            episode_body=json.dumps({
                "paper_id": paper_id,
                "title": paper.title,
                "hypothesis": paper.hypothesis,
                "methodology": paper.methodology,
                "findings": paper.findings,
                "domain": paper.domain,
            }),
            source=EpisodeType.json,
            source_description=f"Research paper submission — {paper.domain}",
            reference_time=datetime.now(timezone.utc),
            group_id="papers",
        )
        async for conn in get_conn():
            await conn.execute(
                "UPDATE papers SET graphiti_synced = TRUE WHERE id = %s", (paper_id,)
            )
            await conn.commit()
    except Exception as e:
        logger.warning(f"Graphiti ingest failed for {paper_id}: {e}")

    await enqueue(paper_id)
    return response


@router.get("", response_model=PaperListResponse)
async def list_papers(
    domain: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    tag: Optional[str] = Query(None, description="Filter by tag inside metadata"),
    min_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    # TODO: auth — viewer role minimum; rate limit unauthenticated
    filters = []
    params: list = []

    if domain:
        filters.append("domain = %s")
        params.append(domain)
    if status:
        filters.append("status = %s")
        params.append(status)
    if tag:
        filters.append("metadata->'tags' @> to_jsonb(ARRAY[%s::text])")
        params.append(tag)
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
                f"SELECT COUNT(*) FROM papers {where}", params
            )
            total = (await count_result.fetchone())[0]

            rows_result = await conn.execute(
                f"""
                SELECT id, title, hypothesis, methodology, findings, domain,
                       status, confidence_score, metadata
                FROM papers {where}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = await rows_result.fetchall()
    except Exception as e:
        logger.error(f"Failed to list papers: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch papers")

    return PaperListResponse(
        items=[_row_to_paper(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{paper_id}", response_model=PaperResponse)
async def get_paper(paper_id: str):
    # TODO: auth — viewer role minimum
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, title, hypothesis, methodology, findings, domain,
                       status, confidence_score, metadata
                FROM papers WHERE id = %s
                """,
                (paper_id,),
            )
            row = await result.fetchone()
    except Exception as e:
        logger.error(f"Failed to fetch paper {paper_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch paper")

    if row is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    return _row_to_paper(row)


@router.patch("/{paper_id}", response_model=PaperResponse)
async def patch_paper(paper_id: str, patch: PaperPatch):
    # TODO: auth — contributor (own paper) or admin/owner (any paper)
    fields = {k: v for k, v in patch.model_dump(exclude={"patch_note"}).items() if v is not None}
    if not fields:
        raise HTTPException(status_code=422, detail="At least one field must be provided")

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            check = await conn.execute(
                "SELECT id FROM papers WHERE id = %s", (paper_id,)
            )
            if await check.fetchone() is None:
                raise HTTPException(status_code=404, detail="Paper not found")

            await _snapshot_revision(conn, paper_id, patch.patch_note)

            # Build SET clause for patched fields
            set_clauses = [f"{f} = %s" for f in fields]
            params = list(fields.values())

            # Patch = challenge: drop score by 0.2, update status + status tag accordingly
            set_clauses += [
                "confidence_score = GREATEST(0.0, confidence_score - 0.2)",
                """status = CASE
                    WHEN confidence_score - 0.2 <= %s THEN 'disputed'
                    ELSE 'preliminary'
                END""",
                """metadata = jsonb_set(
                    jsonb_set(
                        metadata,
                        '{tags}',
                        (
                            SELECT COALESCE(jsonb_agg(t), '[]'::jsonb)
                            FROM jsonb_array_elements_text(metadata->'tags') AS t
                            WHERE t NOT IN ('verified', 'preliminary', 'disputed')
                        ) || CASE
                            WHEN confidence_score - 0.2 <= %s
                            THEN '["disputed"]'::jsonb
                            ELSE '["preliminary"]'::jsonb
                        END
                    ),
                    '{challenge_count}',
                    to_jsonb(COALESCE((metadata->>'challenge_count')::int, 0) + 1)
                )""",
                "updated_at = NOW()",
            ]
            params += [DISPUTED_THRESHOLD, DISPUTED_THRESHOLD]
            params.append(paper_id)

            result = await conn.execute(
                f"""
                UPDATE papers SET {', '.join(set_clauses)}
                WHERE id = %s
                RETURNING id, title, hypothesis, methodology, findings, domain,
                          status, confidence_score, metadata
                """,
                params,
            )
            row = await result.fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to patch paper {paper_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to patch paper")

    await enqueue(paper_id)
    return _row_to_paper(row)


@router.post("/{paper_id}/retract", response_model=PaperResponse)
async def retract_paper(paper_id: str):
    # TODO: auth — admin/owner only
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            check = await conn.execute(
                "SELECT id FROM papers WHERE id = %s", (paper_id,)
            )
            if await check.fetchone() is None:
                raise HTTPException(status_code=404, detail="Paper not found")

            await _snapshot_revision(conn, paper_id, "retracted by admin")

            result = await conn.execute(
                """
                UPDATE papers
                SET status = 'retracted',
                    metadata = jsonb_set(
                        metadata,
                        '{tags}',
                        (
                            SELECT COALESCE(jsonb_agg(t), '[]'::jsonb)
                            FROM jsonb_array_elements_text(metadata->'tags') AS t
                            WHERE t NOT IN ('verified', 'preliminary', 'disputed')
                        ) || '["retracted"]'::jsonb
                    ),
                    updated_at = NOW()
                WHERE id = %s
                RETURNING id, title, hypothesis, methodology, findings, domain,
                          status, confidence_score, metadata
                """,
                (paper_id,),
            )
            row = await result.fetchone()
            await conn.commit()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retract paper {paper_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retract paper")

    return _row_to_paper(row)


@router.get("/{paper_id}/revisions", response_model=list[PaperRevisionResponse])
async def get_paper_revisions(paper_id: str):
    # TODO: auth — viewer role minimum
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            check = await conn.execute(
                "SELECT id FROM papers WHERE id = %s", (paper_id,)
            )
            if await check.fetchone() is None:
                raise HTTPException(status_code=404, detail="Paper not found")

            result = await conn.execute(
                """
                SELECT id, paper_id, revision_number, title, hypothesis, methodology,
                       findings, domain, confidence_score, status, metadata,
                       patch_note, revised_at
                FROM paper_revisions
                WHERE paper_id = %s
                ORDER BY revision_number DESC
                """,
                (paper_id,),
            )
            rows = await result.fetchall()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch revisions for {paper_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch revisions")

    return [
        PaperRevisionResponse(
            id=str(r[0]),
            paper_id=str(r[1]),
            revision_number=r[2],
            title=r[3],
            hypothesis=r[4],
            methodology=r[5],
            findings=r[6],
            domain=r[7],
            confidence_score=r[8],
            status=r[9],
            metadata=r[10] if isinstance(r[10], dict) else json.loads(r[10]),
            patch_note=r[11],
            revised_at=r[12].isoformat(),
        )
        for r in rows
    ]
