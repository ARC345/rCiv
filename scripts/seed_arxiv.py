"""
arXiv seed ingestion script.

Usage:
    pixi run python scripts/seed_arxiv.py --domain cs.AI --recent 500 --classic 500

Fetches the most-cited papers for a domain from arXiv (via Semantic Scholar for
citation counts), inserts them into PostgreSQL + Graphiti, and enqueues
for verification. Idempotent — skips papers already present by arxiv_id.
"""
import argparse
import asyncio
import json
import logging
from datetime import datetime, timezone

import arxiv
import httpx
from psycopg.errors import UniqueViolation

from backend.config import settings
from backend.db.init import init_postgres
from backend.db.postgres import init_pool, get_pool
from backend.worker import enqueue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

SEMANTIC_SCHOLAR_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
INITIAL_SCORE = 0.7


def map_to_paper(paper: dict) -> dict:
    """Map a raw arXiv paper dict to the papers table schema."""
    abstract = paper["abstract"]
    dot = abstract.find(".")
    hypothesis = abstract[: dot + 1].strip() if dot != -1 else abstract

    return {
        "title": paper["title"],
        "hypothesis": hypothesis,
        "methodology": "See full abstract",
        "findings": abstract,
        "domain": paper["domain"],
        "confidence_score": INITIAL_SCORE,
        "metadata": {
            "tags": ["arxiv-seed"],
            "arxiv_id": paper["arxiv_id"],
            "rejection_reasons": [],
            "challenge_count": 0,
            "review_count": 0,
        },
    }


async def fetch_arxiv_ids(domain: str, max_results: int, date_filter: str | None, query_override: str | None = None) -> list[dict]:
    """Fetch papers from arXiv for a domain, returning raw metadata."""
    if query_override:
        query = query_override
        if date_filter:
            query += f" AND submittedDate:{date_filter}"
    else:
        query = f"cat:{domain}"
        if date_filter:
            query += f" AND submittedDate:{date_filter}"

    client = arxiv.Client()
    search = arxiv.Search(
        query=query,
        max_results=max_results * 3,  # overfetch — sort by citations and trim
        sort_by=arxiv.SortCriterion.SubmittedDate,
        sort_order=arxiv.SortOrder.Descending,
    )

    def _fetch() -> list[dict]:
        papers = []
        for result in client.results(search):
            arxiv_id = result.entry_id.split("/abs/")[-1]
            papers.append({
                "arxiv_id": arxiv_id,
                "title": result.title,
                "abstract": result.summary.replace("\n", " ").strip(),
                "domain": domain,
            })
        return papers

    return await asyncio.to_thread(_fetch)


async def enrich_with_citations(papers: list[dict]) -> list[dict]:
    """Add citation counts to papers via Semantic Scholar batch API."""
    ids = [f"ArXiv:{p['arxiv_id']}" for p in papers]
    enriched = {p["arxiv_id"]: p for p in papers}

    headers = {"x-api-key": settings.semantic_scholar_api_key} if settings.semantic_scholar_api_key else {}
    # S2 free tier: 1 req/sec with key, shared pool without
    s2_delay = 1.1 if settings.semantic_scholar_api_key else 5.0
    async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
        for i in range(0, len(ids), 500):
            if i > 0:
                await asyncio.sleep(s2_delay)
            batch = ids[i : i + 500]
            resp = await client.post(
                SEMANTIC_SCHOLAR_BATCH,
                params={"fields": "citationCount,externalIds"},
                json={"ids": batch},
            )
            if resp.status_code == 429:
                logger.warning("Semantic Scholar rate limited — waiting 60s")
                await asyncio.sleep(60.0)
                resp = await client.post(
                    SEMANTIC_SCHOLAR_BATCH,
                    params={"fields": "citationCount,externalIds"},
                    json={"ids": batch},
                )
            if resp.status_code != 200:
                logger.warning(f"Semantic Scholar batch {i} failed: {resp.status_code}")
                continue
            data = resp.json()
            if not isinstance(data, list):
                logger.warning(f"Unexpected Semantic Scholar response format: {type(data)}")
                continue
            for item in data:
                if not item:
                    continue
                ext = item.get("externalIds") or {}
                arxiv_id = ext.get("ArXiv")
                if arxiv_id and arxiv_id in enriched:
                    enriched[arxiv_id]["citation_count"] = item.get("citationCount", 0)

    for p in enriched.values():
        p.setdefault("citation_count", 0)

    return list(enriched.values())


async def already_seeded(conn, arxiv_id: str) -> bool:
    result = await conn.execute(
        "SELECT 1 FROM papers WHERE metadata->>'arxiv_id' = %s LIMIT 1",
        (arxiv_id,),
    )
    return await result.fetchone() is not None


async def insert_paper(conn, arxiv_id: str, mapped: dict) -> str | None:
    """Insert paper into PostgreSQL. Returns paper_id or None if duplicate."""
    if await already_seeded(conn, arxiv_id):
        return None

    try:
        result = await conn.execute(
            """
            INSERT INTO papers (title, hypothesis, methodology, findings, domain,
                                confidence_score, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                mapped["title"],
                mapped["hypothesis"],
                mapped["methodology"],
                mapped["findings"],
                mapped["domain"],
                mapped["confidence_score"],
                json.dumps(mapped["metadata"]),
            ),
        )
        row = await result.fetchone()
        await conn.commit()
        return str(row[0])
    except UniqueViolation:
        await conn.rollback()
        return None


async def ingest_to_graphiti(g, paper_id: str, arxiv_id: str, domain: str, mapped: dict) -> None:
    try:
        await g.add_episode(
            name=mapped["title"],
            episode_body=json.dumps({
                "paper_id": paper_id,
                **{k: mapped[k] for k in ("title", "hypothesis", "methodology", "findings", "domain")},
            }),
            source=EpisodeType.json,
            source_description=f"arXiv seed — {domain}",
            reference_time=datetime.now(timezone.utc),
            group_id="papers",
        )
        pool = await get_pool()
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE papers SET graphiti_synced = TRUE WHERE id = %s", (paper_id,)
            )
            await conn.commit()
    except Exception as e:
        logger.warning(f"Graphiti ingest failed for {paper_id} ({arxiv_id}): {e}")


async def seed(domain: str, recent: int, classic: int) -> None:
    await init_pool()
    await init_postgres()

    AGENTIC_QUERY = (
        "(cat:cs.AI OR cat:cs.MA OR cat:cs.LG) AND "
        "(ti:agent OR abs:agentic OR abs:\"self-improving\" OR abs:\"multi-agent\" OR abs:\"autonomous agent\")"
    )

    logger.info(f"Fetching {recent} recent papers for {domain}...")
    if recent > 0:
        recent_papers = await fetch_arxiv_ids(domain, recent, "[20250101 TO 99991231]", query_override=AGENTIC_QUERY)
        recent_papers = await enrich_with_citations(recent_papers)
        recent_papers = sorted(recent_papers, key=lambda p: p["citation_count"], reverse=True)[:recent]
    else:
        recent_papers = []

    logger.info(f"Fetching {classic} classic papers for {domain}...")
    if classic > 0:
        classic_papers = await fetch_arxiv_ids(domain, classic, "[19900101 TO 20241231]", query_override=AGENTIC_QUERY)
        classic_papers = await enrich_with_citations(classic_papers)
        classic_papers = sorted(classic_papers, key=lambda p: p["citation_count"], reverse=True)[:classic]
    else:
        classic_papers = []

    all_papers = list({p["arxiv_id"]: p for p in recent_papers + classic_papers}.values())

    inserted = skipped = 0
    pool = await get_pool()
    for paper in all_papers:
        arxiv_id = paper["arxiv_id"]
        mapped = map_to_paper(paper)
        async with pool.connection() as conn:
            paper_id = await insert_paper(conn, arxiv_id, mapped)
        if paper_id is None:
            skipped += 1
            continue
        await enqueue(paper_id)
        inserted += 1
        logger.info(f"Inserted {arxiv_id} (citations={paper['citation_count']}) → {paper_id}")

    logger.info(f"Done. inserted={inserted} skipped={skipped}")
    logger.info("Graphiti ingest skipped — verification worker will handle it per paper.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed rCiv with arXiv papers")
    parser.add_argument("--domain", default="cs.AI")
    parser.add_argument("--recent", type=int, default=500)
    parser.add_argument("--classic", type=int, default=500)
    args = parser.parse_args()
    asyncio.run(seed(args.domain, args.recent, args.classic))
