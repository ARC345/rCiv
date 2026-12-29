import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from litellm import acompletion
from pydantic import BaseModel, Field

from backend.agents.base import export_llm_keys, llm_target
from backend.auth import require_role
from backend.config import settings
from backend.constants import (
    LLM_RETRIES,
    LLM_TIMEOUT_SECONDS,
    QUERY_DEFAULT_LIMIT,
    QUERY_MAX_LENGTH,
)
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.resolve import (
    _node_search_config,
)  # shared node-search recipe (threshold + limit)
from backend.scoring.ranking import rank_claim

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/query", tags=["query"], dependencies=[Depends(require_role("viewer"))]
)
export_llm_keys()


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=QUERY_MAX_LENGTH)
    limit: int = Field(default=QUERY_DEFAULT_LIMIT, ge=1, le=100)


class RankedClaim(BaseModel):
    id: str
    text: str
    claim_type: str
    confidence: float
    source_count: int
    rank_score: float


class QueryResponse(BaseModel):
    query: str
    answer: str
    ranked_claims: list[RankedClaim]


@router.post("", response_model=QueryResponse)
async def query_claims(request: QueryRequest):
    try:
        g = await get_graphiti()
        results = await g.search_(
            query=request.query,
            config=_node_search_config(request.limit),
            group_ids=["claims"],
        )
        nodes = list(getattr(results, "nodes", []))
    except Exception as e:
        logger.error("query search failed: %s", e)
        raise HTTPException(503, "Search unavailable")

    if not nodes:
        return QueryResponse(
            query=request.query, answer="No relevant claims found.", ranked_claims=[]
        )

    ranked = await _rank_nodes(nodes, request.limit)
    context = "\n".join(f"- [confidence {c.confidence:.2f}] {c.text}" for c in ranked)

    try:
        resp = await acompletion(
            **llm_target(settings.llm_model),
            timeout=LLM_TIMEOUT_SECONDS,
            num_retries=LLM_RETRIES,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a research assistant. Answer using only the provided claims. "
                        "Each carries a confidence score — reflect uncertainty where it is low. Be concise."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Claims:\n{context}\n\nQuestion: {request.query}",
                },
            ],
        )
        # Provider may return None content (empty/tool completion); keep answer a str
        # so the response model never fails validation (which would 500, not degrade).
        answer = resp.choices[0].message.content or "No answer generated."
    except Exception as e:
        logger.error("query synthesis failed: %s", e)
        raise HTTPException(503, "LLM synthesis unavailable")

    return QueryResponse(query=request.query, answer=answer, ranked_claims=ranked)


async def _rank_nodes(nodes, limit: int) -> list[RankedClaim]:
    """Map candidate claim NODES back to canonical PostgreSQL rows (resolved only — merged
    claims have no node and never appear), then rank by confidence * relevance * recency."""
    # Keep only syntactically-valid UUID claim_ids — one malformed node would
    # otherwise fail the whole `::uuid[]` cast and silently drop every result.
    claim_ids = []
    for n in nodes:
        cid = (n.attributes or {}).get("claim_id")
        if not cid:
            continue
        try:
            uuid.UUID(str(cid))
        except (ValueError, TypeError):
            logger.warning("query: skipping node with non-uuid claim_id %r", cid)
            continue
        claim_ids.append(str(cid))
    if not claim_ids:
        return []
    # Per-node cosine isn't exposed by RRF; approximate relevance by retrieval position.
    relevance = {
        cid: max(0.1, 1.0 - i / len(claim_ids)) for i, cid in enumerate(claim_ids)
    }
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            rows = await (
                await conn.execute(
                    """
                SELECT c.id, c.text, c.claim_type, c.confidence, c.created_at,
                       (SELECT COUNT(*) FROM claim_sources cs WHERE cs.claim_id = c.id)
                FROM claims c
                WHERE c.id = ANY(%s::uuid[]) AND c.status = 'resolved'
                """,
                    (claim_ids,),
                )
            ).fetchall()
    except Exception as e:
        logger.warning("query ranking fetch failed: %s", e)
        return []

    scored = [(rank_claim(r[3], relevance.get(str(r[0]), 0.5), r[4]), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        RankedClaim(
            id=str(r[0]),
            text=r[1],
            claim_type=r[2],
            confidence=r[3],
            source_count=int(r[5]),
            rank_score=round(s, 4),
        )
        for s, r in scored[:limit]
    ]
