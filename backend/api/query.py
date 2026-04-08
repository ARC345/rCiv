import logging
import os

from fastapi import APIRouter, HTTPException
from litellm import acompletion
from pydantic import BaseModel

from backend.config import settings
from backend.db.graphiti_client import get_graphiti

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["query"])

os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)


class QueryRequest(BaseModel):
    query: str
    limit: int = 5


class QueryResponse(BaseModel):
    query: str
    answer: str
    sources: list[str]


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
        return QueryResponse(query=request.query, answer="No relevant research found.", sources=[])

    context = "\n\n".join(f"- {edge.fact}" for edge in results)
    sources = [edge.name for edge in results if edge.name]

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

    return QueryResponse(query=request.query, answer=answer, sources=sources)
