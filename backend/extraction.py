"""
Claim extraction runner.

Pulls a paper from PostgreSQL, runs ClaimExtractorAgent, writes claim nodes
to Graphiti via add_triplet, and persists claims to the claims table.
"""

import logging

from backend.agents.claim_extractor import ClaimExtractorAgent
from backend.config import settings
from backend.db.claims_graph import add_claim_to_graph
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim
from backend.scoring.ranking import cosine_similarity

logger = logging.getLogger(__name__)


async def run_extraction(paper_id: str) -> None:
    """Extract claims from a paper and persist them."""
    pool = await get_pool()

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT title, domain, body FROM papers WHERE id = %s",
            (paper_id,),
        )
        row = await result.fetchone()

    if row is None:
        logger.error("Paper %s not found for extraction", paper_id)
        return

    title, domain, body = row

    if not body:
        logger.warning("Paper %s has no body — skipping claim extraction", paper_id)
        await _mark_extracted(pool, paper_id)
        return

    agent = ClaimExtractorAgent()
    try:
        claims = await agent.run(
            paper_id=paper_id,
            title=title,
            domain=domain,
            body=body,
        )
    except Exception as e:
        logger.error("Claim extraction failed for paper %s: %s", paper_id, e)
        return

    if not claims:
        logger.info("No claims extracted from paper %s", paper_id)
        await _mark_extracted(pool, paper_id)
        return

    graphiti = await get_graphiti()

    # Fetch embeddings for existing claims on this paper for dedup
    async with pool.connection() as conn:
        existing_rows = await (
            await conn.execute(
                "SELECT text FROM claims WHERE paper_id = %s", (paper_id,)
            )
        ).fetchall()
    existing_texts = [r[0] for r in existing_rows]
    existing_embeddings = []
    for text in existing_texts:
        emb = await graphiti.embedder.create(input_data=[text])
        existing_embeddings.append(emb)

    persisted = 0
    for claim in claims:
        # Embedding dedup — skip if too similar to any stored or already-accepted claim
        claim_emb = await graphiti.embedder.create(input_data=[claim["text"]])
        if any(
            cosine_similarity(claim_emb, ex) >= settings.claim_dedup_threshold
            for ex in existing_embeddings
        ):
            logger.debug(
                "Skipping duplicate claim (embedding dedup): %s", claim["text"][:60]
            )
            continue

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

        existing_embeddings.append(claim_emb)
        persisted += 1

    await _mark_extracted(pool, paper_id)
    logger.info(
        "Extracted %d claims from paper %s (%d skipped as duplicates)",
        persisted,
        paper_id,
        len(claims) - persisted,
    )


async def _mark_extracted(pool, paper_id: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE papers SET claims_extracted = TRUE WHERE id = %s", (paper_id,)
        )
        await conn.commit()
