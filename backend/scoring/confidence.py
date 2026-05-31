import logging

from backend.constants import (
    SCORE_MIN,
    SCORE_MAX,
    VERIFIED_THRESHOLD,
    DISPUTED_THRESHOLD,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Claim-native confidence stubs
# ---------------------------------------------------------------------------


def get_initial_confidence_for_paper() -> float:
    """
    Default confidence for a newly submitted paper, before any claims are evaluated.
    TODO: calibrate default from real submission data — may differ by source type
    (agent-submitted vs human-submitted vs arxiv-seed).
    """
    return 0.5


def get_initial_confidence_for_claim(claim_type: str) -> float:
    """
    Default confidence for a newly extracted claim by type.
    Empirical claims start lower — they require evidence, not just assertion.
    TODO: calibrate per-type defaults using the claims eval harness
    (backend/tests/test_claims_eval.py) once real claim data exists.
    TODO: factor in source trust — claims from high-reputation sources
    should start higher than anonymous submissions.
    """
    defaults = {
        "empirical": 0.3,
        "methodological": 0.4,
        "conceptual": 0.5,
        "boundary": 0.4,
    }
    return defaults.get(claim_type, 0.4)


def compute_claim_confidence(
    supports_weight: float, contradicts_weight: float
) -> float:
    """
    Compute claim confidence from aggregated edge weights.
    Stub: simple normalised difference.
    TODO: replace with decay + source-diversity weighted model (model C).
    """
    raw = (supports_weight - contradicts_weight + 1.0) / 2.0
    return max(SCORE_MIN, min(SCORE_MAX, raw))


def get_source_diversity_multiplier(
    existing_source_ids: list[str], new_source_id: str
) -> float:
    """
    Return a weight multiplier based on how much diversity this source adds.
    Same source contributing again gets diminishing weight.
    Stub: returns 0.5 if source already contributed, 1.0 otherwise.
    TODO: implement full diversity decay curve.
    """
    if new_source_id in existing_source_ids:
        return 0.5
    return 1.0


def derive_paper_confidence(claim_scores: list[float]) -> float:
    """
    Derive paper confidence as mean of its claim scores.
    Returns initial default if no claims yet.
    TODO: weight by claim type (primary claims count more than supporting claims).
    """
    if not claim_scores:
        return get_initial_confidence_for_paper()
    return max(SCORE_MIN, min(SCORE_MAX, sum(claim_scores) / len(claim_scores)))


async def update_claim_confidence(
    claim_id: str, stance: str, weight: float, source_id: str
) -> float:
    """
    Apply an agent or human verdict to a claim.
    Stance: 'supports' | 'contradicts' | 'qualifies'
    weight: strength of the evidence (0.0 to 1.0)
    source_id: identifier of the evaluator (agent name, human ID, etc.)

    Uses a weighted running average: each new verdict nudges the claim's
    confidence based on stance polarity. Supports push up, contradicts
    push down, qualifies apply a small adjustment in either direction
    proportional to the weight.

    Returns new claim confidence score.
    """
    from backend.db.postgres import get_pool

    pool = await get_pool()

    # Get current claim data
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT confidence_score, status FROM claims WHERE id = %s",
            (claim_id,),
        )
        row = await result.fetchone()

    if row is None:
        logger.error("Claim %s not found for confidence update", claim_id)
        raise ValueError(f"Claim {claim_id} not found")

    current_score, _ = row

    # Stance polarity multipliers
    polarity = {"supports": 1.0, "contradicts": -1.0, "qualifies": 0.3}
    direction = polarity.get(stance, 0.0)

    # Compute delta: weight * direction, scaled so a full-weight support
    # at 0.5 current score moves ~0.05 toward 1.0 (soft update).
    step = 0.1 * weight * direction
    new_score = max(SCORE_MIN, min(SCORE_MAX, current_score + step))

    # Persist the update
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE claims SET confidence_score = %s, updated_at = NOW() WHERE id = %s",
            (new_score, claim_id),
        )
        await conn.commit()

    # Update status based on new score
    await update_claim_status(claim_id, new_score)

    logger.info(
        "Claim %s confidence: %.3f -> %.3f (stance=%s, weight=%.2f, source=%s)",
        claim_id, current_score, new_score, stance, weight, source_id,
    )
    return new_score


async def derive_and_persist_paper_confidence(paper_id: str) -> float:
    """
    Recompute paper confidence from its current claim scores and persist it.
    Called after any claim on this paper is updated.

    Paper confidence = weighted mean of claim scores, where each claim
    type has a different weight (primary claims like empirical count more
    than supporting claims like conceptual).

    Returns the new paper confidence score.
    """
    from backend.db.postgres import get_pool

    pool = await get_pool()

    # Fetch all claims for this paper
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT confidence_score, claim_type FROM claims WHERE paper_id = %s",
            (paper_id,),
        )
        rows = await result.fetchall()

    if not rows:
        logger.info("No claims for paper %s — using default confidence", paper_id)
        return get_initial_confidence_for_paper()

    # Type-based weights: empirical findings are most informative,
    # boundary and conceptual are supporting signals
    type_weight = {
        "empirical": 1.5,
        "methodological": 1.2,
        "conceptual": 0.8,
        "boundary": 0.8,
    }

    total_weight = 0.0
    weighted_sum = 0.0
    for score, claim_type in rows:
        w = type_weight.get(claim_type, 1.0)
        weighted_sum += score * w
        total_weight += w

    paper_score = max(SCORE_MIN, min(SCORE_MAX, weighted_sum / total_weight))

    # Persist
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE papers
            SET confidence_score = %s, updated_at = NOW()
            WHERE id = %s
            """,
            (paper_score, paper_id),
        )
        await conn.commit()

    # Also update status/tags based on new score
    await assign_tags(paper_id, paper_score)

    logger.info(
        "Paper %s confidence set to %.3f (from %d claims)",
        paper_id, paper_score, len(rows),
    )
    return paper_score


async def update_confidence(paper_id: str, delta: float) -> float:
    """Apply delta to confidence_score, clamped to [0, 1]. Returns new score."""
    from backend.db.postgres import get_pool

    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            UPDATE papers
            SET confidence_score = GREATEST(%s, LEAST(%s, confidence_score + %s)),
                updated_at = NOW()
            WHERE id = %s
            RETURNING confidence_score
            """,
            (SCORE_MIN, SCORE_MAX, delta, paper_id),
        )
        row = await result.fetchone()
        await conn.commit()
    return float(row[0])


async def assign_tags(paper_id: str, score: float) -> tuple[str, list[str]]:
    """
    Derive status from score and persist it. Metadata tags are not touched —
    they hold only non-status epistemic labels (court-ruled, conflicting, etc.).
    Returns (status, metadata tags list).
    """
    from backend.db.postgres import get_pool

    if score >= VERIFIED_THRESHOLD:
        status = "verified"
    elif score <= DISPUTED_THRESHOLD:
        status = "disputed"
    else:
        status = "preliminary"

    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            UPDATE papers
            SET status = %s, updated_at = NOW()
            WHERE id = %s
            RETURNING tags
            """,
            (status, paper_id),
        )
        row = await result.fetchone()
        await conn.commit()

    return status, list(row[0]) if row[0] else []


async def update_claim_status(claim_id: str, score: float) -> str:
    """
    Derive claim status from confidence score and persist it.
    Returns the new status string.
    """
    from backend.db.postgres import get_pool

    if score >= VERIFIED_THRESHOLD:
        status = "verified"
    elif score <= DISPUTED_THRESHOLD:
        status = "disputed"
    else:
        status = "preliminary"

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE claims SET status = %s, updated_at = NOW() WHERE id = %s",
            (status, claim_id),
        )
        await conn.commit()

    logger.info("Claim %s status set to %s (score=%.3f)", claim_id, status, score)
    return status


async def add_tag(paper_id: str, tag: str) -> None:
    """Add a tag to a paper if not already present."""
    from backend.db.postgres import get_pool

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE papers
            SET tags = CASE WHEN %s = ANY(tags) THEN tags ELSE array_append(tags, %s) END,
                updated_at = NOW()
            WHERE id = %s
            """,
            (tag, tag, paper_id),
        )
        await conn.commit()


async def remove_tag(paper_id: str, tag: str) -> None:
    """Remove a tag from a paper."""
    from backend.db.postgres import get_pool

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE papers SET tags = array_remove(tags, %s), updated_at = NOW() WHERE id = %s",
            (tag, paper_id),
        )
        await conn.commit()
