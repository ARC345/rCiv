"""
Claim extraction runner.

Pulls a paper from PostgreSQL, runs ClaimExtractorAgent, writes claim nodes
to Graphiti via add_triplet, and persists claims to the claims table.
"""
import logging

from backend.agents.claim_extractor import ClaimExtractorAgent
from backend.db.claims_graph import add_claim_to_graph
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)


async def run_extraction(paper_id: str) -> None:
    """Extract claims from a paper and persist them."""
    pool = await get_pool()

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT title, hypothesis, methodology, findings, domain FROM papers WHERE id = %s",
            (paper_id,),
        )
        row = await result.fetchone()

    if row is None:
        logger.error("Paper %s not found for extraction", paper_id)
        return

    title, hypothesis, methodology, findings, domain = row

    agent = ClaimExtractorAgent()
    try:
        claims = await agent.run(
            paper_id=paper_id,
            title=title,
            hypothesis=hypothesis,
            methodology=methodology,
            findings=findings,
            domain=domain,
        )
    except Exception as e:
        logger.error("Claim extraction failed for paper %s: %s", paper_id, e)
        return

    if not claims:
        logger.info("No claims extracted from paper %s", paper_id)
        await _mark_extracted(pool, paper_id)
        return

    graphiti = await get_graphiti()

    for claim in claims:
        graphiti_uuid = await add_claim_to_graph(
            graphiti=graphiti,
            paper_id=paper_id,
            paper_title=title,
            claim_text=claim["text"],
            claim_type=claim["type"],
            stance=claim["stance"],
        )

        initial_score = get_initial_confidence_for_claim(claim["type"])

        async with pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO claims (paper_id, text, claim_type, confidence_score, graphiti_node_uuid)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (paper_id, claim["text"], claim["type"], initial_score, graphiti_uuid),
            )
            await conn.commit()

    await _mark_extracted(pool, paper_id)
    logger.info("Extracted %d claims from paper %s", len(claims), paper_id)


async def _mark_extracted(pool, paper_id: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE papers SET claims_extracted = TRUE WHERE id = %s", (paper_id,)
        )
        await conn.commit()
