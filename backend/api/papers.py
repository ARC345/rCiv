import json
import logging
from datetime import datetime, timezone
from fastapi import APIRouter
from pydantic import BaseModel
from graphiti_core.nodes import EpisodeType
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn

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
    except Exception as exc:
        logger.warning("Graphiti ingest failed for paper %s: %s", paper_id, exc)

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
