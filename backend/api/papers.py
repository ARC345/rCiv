import json
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from graphiti_core.nodes import EpisodeType
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn
from backend.worker import enqueue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/papers", tags=["papers"])


class PaperSubmission(BaseModel):
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str


class PaperResponse(BaseModel):
    id: str
    title: str
    hypothesis: str
    methodology: str
    findings: str
    domain: str
    status: str
    confidence_score: float
    tags: list[str]


@router.post("", status_code=201, response_model=PaperResponse)
async def submit_paper(paper: PaperSubmission):
    # Insert into PostgreSQL — source of truth for paper state
    try:
        async for conn in get_conn():
            result = await conn.execute(
                """
                INSERT INTO papers (title, hypothesis, methodology, findings, domain)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, status, confidence_score, tags
                """,
                (paper.title, paper.hypothesis, paper.methodology, paper.findings, paper.domain),
            )
            row = await result.fetchone()
            await conn.commit()
            paper_id = str(row[0])
            status = row[1]
            confidence_score = row[2]
            tags = list(row[3])
    except Exception as e:
        logger.error(f"Failed to insert paper into PostgreSQL: {e}")
        raise HTTPException(status_code=500, detail="Failed to store paper")

    # Ingest into Graphiti for graph relationships + semantic search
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
        # Mark as synced to graph
        async for conn in get_conn():
            await conn.execute(
                "UPDATE papers SET graphiti_synced = TRUE WHERE id = %s",
                (paper_id,),
            )
            await conn.commit()
    except Exception as e:
        logger.warning(f"Graphiti ingest failed for paper {paper_id}: {e}. Paper stored in PostgreSQL but not in graph.")

    await enqueue(paper_id)

    return PaperResponse(
        id=paper_id,
        title=paper.title,
        hypothesis=paper.hypothesis,
        methodology=paper.methodology,
        findings=paper.findings,
        domain=paper.domain,
        status=status,
        confidence_score=confidence_score,
        tags=tags,
    )


@router.get("/{paper_id}", response_model=PaperResponse)
async def get_paper(paper_id: str):
    try:
        async for conn in get_conn():
            result = await conn.execute(
                """
                SELECT id, title, hypothesis, methodology, findings, domain,
                       status, confidence_score, tags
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
    return PaperResponse(
        id=str(row[0]),
        title=row[1],
        hypothesis=row[2],
        methodology=row[3],
        findings=row[4],
        domain=row[5],
        status=row[6],
        confidence_score=row[7],
        tags=list(row[8]),
    )
