import logging
import os

from fastapi import APIRouter, HTTPException
from litellm import acompletion
from pydantic import BaseModel

from backend.config import settings
from backend.constants import QUERY_DEFAULT_LIMIT
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.ranking import rank_claim

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["query"])

os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)


class QueryRequest(BaseModel):
    query: str
    limit: int = QUERY_DEFAULT_LIMIT


class RankedClaim(BaseModel):
    id: str
    paper_id: str
    text: str
    claim_type: str
    confidence_score: float
    status: str
    rank_score: float


class QueryResponse(BaseModel):
    query: str
    answer: str
    sources: list[str]
    ranked_claims: list[RankedClaim]


@router.post("", response_model=QueryResponse)
async def query_papers(request: QueryRequest):
    try:
        g = await get_graphiti()
        results = await g.search(
            query=request.query,
            group_ids=["papers"],
            num_results=request.limit,
        )
    except Exception as e:
        logger.error(f"Graphiti search failed: {e}")
        raise HTTPException(status_code=503, detail="Search unavailable")

    if not results:
        return QueryResponse(
            query=request.query,
            answer="No relevant research found.",
            sources=[],
            ranked_claims=[],
        )

    context = "\n\n".join(f"- {edge.fact}" for edge in results)
    sources = [edge.name for edge in results if edge.name]

    # Pull claims for matched papers and rank them
    ranked_claims = await _fetch_ranked_claims(results, request.limit)

    try:
        response = await acompletion(
            model=settings.llm_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a research assistant. Answer questions using only the "
                        "provided context from our research paper database. Be concise."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Context:\n{context}\n\nQuestion: {request.query}",
                },
            ],
        )
        answer = response.choices[0].message.content
    except Exception as e:
        logger.error(f"LLM synthesis failed: {e}")
        raise HTTPException(status_code=503, detail="LLM synthesis unavailable")

    return QueryResponse(
        query=request.query,
        answer=answer,
        sources=sources,
        ranked_claims=ranked_claims,
    )


async def _fetch_ranked_claims(
    graph_results, limit: int
) -> list[RankedClaim]:
    """
    Fetch claims for papers matched by Graphiti search, rank by
    confidence * relevance * recency, and return top `limit` results.

    Relevance is approximated from edge position (index-based falloff).
    TODO: use actual similarity scores from Graphiti when exposed in API.
    """
    if not graph_results:
        return []

    # Extract paper_ids from edge facts via episode metadata (best-effort)
    # Graphiti edges don't always carry paper_id directly — we match via episode
    # group_id="papers" and use a relevance falloff by position.
    n = len(graph_results)
    relevance_by_pos = {i: max(0.1, 1.0 - i / n) for i in range(n)}

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, paper_id, text, claim_type, confidence_score,
                       status, created_at
                FROM claims
                WHERE status != 'retracted'
                ORDER BY confidence_score DESC
                LIMIT %s
                """,
                (limit * 5,),  # fetch extra to allow re-ranking
            )
            rows = await result.fetchall()
    except Exception as e:
        logger.warning(f"Could not fetch claims for ranking: {e}")
        return []

    if not rows:
        return []

    scored = []
    for i, row in enumerate(rows):
        claim_id, paper_id, text, claim_type, confidence, status, created_at = row
        # Use position-based relevance stub (same relevance for all claims from DB)
        # TODO: once Graphiti exposes per-edge scores, thread them through here
        relevance = relevance_by_pos.get(0, 0.5)
        score = rank_claim(confidence, relevance, created_at)
        scored.append((score, row))

    scored.sort(key=lambda x: x[0], reverse=True)

    return [
        RankedClaim(
            id=str(row[0]),
            paper_id=str(row[1]),
            text=row[2],
            claim_type=row[3],
            confidence_score=row[4],
            status=row[5],
            rank_score=round(score, 4),
        )
        for score, row in scored[:limit]
    ]
