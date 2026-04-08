from backend.db.postgres import get_pool

SCORE_MIN = 0.0
SCORE_MAX = 1.0
VERIFIED_THRESHOLD = 0.95
DISPUTED_THRESHOLD = 0.30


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
    Derive status from score and update the status-derived tag in metadata.
    Preserves all other tags (court-ruled, conflicting, etc.).
    Returns (status, full tags list).
    """
    status_tags = ["verified", "preliminary", "disputed"]

    if score >= VERIFIED_THRESHOLD:
        status = "verified"
    elif score <= DISPUTED_THRESHOLD:
        status = "disputed"
    else:
        status = "preliminary"

    pool = await get_pool()
    async with pool.connection() as conn:
        # Remove all status-derived tags, then add the current one
        result = await conn.execute(
            """
            UPDATE papers
            SET status = %s,
                metadata = jsonb_set(
                    metadata,
                    '{tags}',
                    (
                        SELECT COALESCE(jsonb_agg(t), '[]'::jsonb)
                        FROM jsonb_array_elements_text(metadata->'tags') AS t
                        WHERE t NOT IN ('verified', 'preliminary', 'disputed')
                    ) || to_jsonb(ARRAY[%s::text])
                ),
                updated_at = NOW()
            WHERE id = %s
            RETURNING metadata->'tags'
            """,
            (status, status, paper_id),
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
        tags = [status]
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
