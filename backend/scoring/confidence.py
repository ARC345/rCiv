from backend.constants import SCORE_MIN, SCORE_MAX, VERIFIED_THRESHOLD, DISPUTED_THRESHOLD
from backend.db.postgres import get_pool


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


def compute_claim_confidence(supports_weight: float, contradicts_weight: float) -> float:
    """
    Compute claim confidence from aggregated edge weights.
    Stub: simple normalised difference.
    TODO: replace with decay + source-diversity weighted model (model C).
    """
    raw = (supports_weight - contradicts_weight + 1.0) / 2.0
    return max(SCORE_MIN, min(SCORE_MAX, raw))


def get_source_diversity_multiplier(existing_source_ids: list[str], new_source_id: str) -> float:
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


async def update_claim_confidence(claim_id: str, stance: str, weight: float, source_id: str) -> float:
    """
    Apply an agent or human verdict to a claim.
    Stance: 'supports' | 'contradicts' | 'qualifies'
    Returns new claim confidence score.
    TODO: implement once claims table exists.
    """
    raise NotImplementedError("claims table not yet created")


async def derive_and_persist_paper_confidence(paper_id: str) -> float:
    """
    Recompute paper confidence from its current claim scores and persist it.
    Called after any claim on this paper is updated.
    TODO: implement once claims table exists.
    """
    raise NotImplementedError("claims table not yet created")


async def update_confidence(paper_id: str, delta: float) -> float:
    """Apply delta to confidence_score, clamped to [0, 1]. Returns new score."""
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
            RETURNING metadata->'tags'
            """,
            (status, paper_id),
        )
        row = await result.fetchone()
        await conn.commit()

    import json
    raw = row[0]
    if isinstance(raw, list):
        tags = raw
    elif raw:
        tags = json.loads(raw)
    else:
        tags = []
    return status, tags


async def add_tag(paper_id: str, tag: str) -> None:
    """Add a tag to a paper's metadata if not already present."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE papers
            SET metadata = jsonb_set(
                metadata,
                '{tags}',
                CASE
                    WHEN metadata->'tags' @> to_jsonb(ARRAY[%s::text])
                    THEN metadata->'tags'
                    ELSE metadata->'tags' || to_jsonb(ARRAY[%s::text])
                END
            ),
            updated_at = NOW()
            WHERE id = %s
            """,
            (tag, tag, paper_id),
        )
        await conn.commit()


async def remove_tag(paper_id: str, tag: str) -> None:
    """Remove a specific tag from a paper's metadata."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE papers
            SET metadata = jsonb_set(
                metadata,
                '{tags}',
                (
                    SELECT COALESCE(jsonb_agg(t), '[]'::jsonb)
                    FROM jsonb_array_elements_text(metadata->'tags') AS t
                    WHERE t != %s
                )
            ),
            updated_at = NOW()
            WHERE id = %s
            """,
            (tag, paper_id),
        )
        await conn.commit()


async def increment_metadata_count(paper_id: str, field: str) -> None:
    """Increment a numeric counter in metadata (e.g. challenge_count, review_count)."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE papers
            SET metadata = jsonb_set(
                metadata,
                %s,
                to_jsonb(COALESCE((metadata->>%s)::int, 0) + 1)
            ),
            updated_at = NOW()
            WHERE id = %s
            """,
            ([field], field, paper_id),
        )
        await conn.commit()
