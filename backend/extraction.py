"""
Claim extraction runner.

Pulls a paper from PostgreSQL, runs ClaimExtractorAgent, writes claim nodes
to Graphiti via add_triplet, and persists claims to the claims table.
"""

import asyncio
import logging

from backend.agents.claim_extractor import ClaimExtractorAgent
from backend.config import settings
from backend.db.claims_graph import add_claim_to_graph
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim
from backend.scoring.ranking import cosine_similarity

logger = logging.getLogger(__name__)

# Minimum body length (characters) to attempt extraction
_MIN_BODY_LENGTH = 50
# Maximum body length — truncate to avoid exceeding LLM context
_MAX_BODY_LENGTH = 32_000
# Max retries for LLM call
_MAX_LLM_RETRIES = 2
# Timeout for the full extraction flow per paper (seconds)
_EXTRACTION_TIMEOUT = 120


async def run_extraction(paper_id: str) -> None:
    """Extract claims from a paper and persist them.

    Handles these edge cases gracefully:
    - Paper not found — logs and returns
    - Empty or very short body — skips extraction, marks as extracted
    - LLM failure — retries once, then skips (paper stays queued for retry)
    - Graphiti unavailable — persists claims to PostgreSQL without graph nodes
    - Embedding dedup errors — falls through (allows duplicates rather than blocking)
    """
    try:
        await asyncio.wait_for(
            _do_extraction(paper_id), timeout=_EXTRACTION_TIMEOUT
        )
    except asyncio.TimeoutError:
        logger.error("Extraction timed out for paper %s", paper_id)
    except Exception:
        logger.exception("Unexpected error extracting claims for paper %s", paper_id)


async def _do_extraction(paper_id: str) -> None:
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

    # Edge case: empty or very short body
    if not body or len(body.strip()) < _MIN_BODY_LENGTH:
        logger.warning(
            "Paper %s has no body or body too short (%d chars) — skipping claim extraction",
            paper_id,
            len(body) if body else 0,
        )
        await _mark_extracted(pool, paper_id)
        return

    # Truncate extremely long bodies to avoid LLM context overflow
    if len(body) > _MAX_BODY_LENGTH:
        logger.warning(
            "Paper %s body is %d chars — truncating to %d",
            paper_id,
            len(body),
            _MAX_BODY_LENGTH,
        )
        body = body[:_MAX_BODY_LENGTH]

    agent = ClaimExtractorAgent()

    # Retry LLM call on transient failures
    last_error = None
    claims = None
    for attempt in range(1, _MAX_LLM_RETRIES + 1):
        try:
            claims = await agent.run(
                paper_id=paper_id,
                title=title,
                domain=domain,
                body=body,
            )
            break
        except Exception as e:
            last_error = e
            logger.warning(
                "Claim extraction attempt %d/%d failed for paper %s: %s",
                attempt, _MAX_LLM_RETRIES, paper_id, e,
            )
            if attempt < _MAX_LLM_RETRIES:
                await asyncio.sleep(1.0 * attempt)  # linear backoff

    if claims is None:
        logger.error(
            "Claim extraction failed for paper %s after %d attempts: %s",
            paper_id, _MAX_LLM_RETRIES, last_error,
        )
        # Do NOT mark as extracted — paper stays in queue for retry on next worker tick
        return

    if not claims:
        logger.info("No claims extracted from paper %s", paper_id)
        await _mark_extracted(pool, paper_id)
        return

    # Get Graphiti client (may be unavailable)
    graphiti = None
    try:
        graphiti = await get_graphiti()
    except Exception as e:
        logger.warning(
            "Graphiti unavailable for paper %s — claims will be stored without graph nodes: %s",
            paper_id, e,
        )

    # Fetch embeddings for existing claims on this paper for dedup
    async with pool.connection() as conn:
        existing_rows = await (
            await conn.execute(
                "SELECT text FROM claims WHERE paper_id = %s", (paper_id,)
            )
        ).fetchall()
    existing_texts = [r[0] for r in existing_rows]

    # Batch compute embeddings for existing claims
    existing_embeddings = []
    if graphiti and existing_texts:
        for text in existing_texts:
            try:
                emb = await graphiti.embedder.create(input_data=[text])
                existing_embeddings.append(emb)
            except Exception as e:
                logger.debug(
                    "Failed to compute embedding for existing claim on paper %s: %s",
                    paper_id, e,
                )
                existing_embeddings.append(None)

    persisted = 0
    for claim in claims:
        # Embedding dedup — skip if too similar to any stored claim
        claim_emb = None
        is_duplicate = False
        if graphiti:
            try:
                claim_emb = await graphiti.embedder.create(
                    input_data=[claim["text"]]
                )
            except Exception as e:
                logger.debug(
                    "Failed to compute embedding for new claim on paper %s: %s",
                    paper_id, e,
                )
                claim_emb = None

            if claim_emb and existing_embeddings:
                is_duplicate = False
                for ex_emb in existing_embeddings:
                    if ex_emb is None:
                        continue
                    try:
                        sim = cosine_similarity(claim_emb, ex_emb)
                        if sim >= settings.claim_dedup_threshold:
                            is_duplicate = True
                            break
                    except Exception:
                        continue

                if is_duplicate:
                    logger.debug(
                        "Skipping duplicate claim (embedding dedup): %s",
                        claim["text"][:60],
                    )
                    continue

        # Add to graph (best-effort)
        graphiti_uuid = None
        if graphiti:
            try:
                graphiti_uuid = await add_claim_to_graph(
                    graphiti=graphiti,
                    paper_id=paper_id,
                    paper_title=title,
                    claim_text=claim["text"],
                    claim_type=claim["type"],
                    stance=claim["stance"],
                )
            except Exception as e:
                logger.warning(
                    "Failed to add claim to graph for paper %s: %s",
                    paper_id, e,
                )

        initial_score = get_initial_confidence_for_claim(claim["type"])

        async with pool.connection() as conn:
            try:
                await conn.execute(
                    """
                    INSERT INTO claims (paper_id, text, claim_type, confidence_score, graphiti_node_uuid)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (paper_id, claim["text"], claim["type"], initial_score, graphiti_uuid),
                )
                await conn.commit()
                persisted += 1

                # Track embedding for dedup within this batch
                if graphiti and claim_emb is not None:
                    existing_embeddings.append(claim_emb)
            except Exception as e:
                logger.error(
                    "Failed to persist claim for paper %s: %s",
                    paper_id, e,
                )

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
