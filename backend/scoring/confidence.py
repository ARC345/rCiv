from backend.db.postgres import get_pool

_SCORE_MIN = 0.1
_SCORE_MAX = 0.95


async def update_confidence(paper_id: str, delta: float) -> float:
    """Apply delta to paper's confidence_score, clamped to [0.1, 0.95]. Returns new score."""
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
            (_SCORE_MIN, _SCORE_MAX, delta, paper_id),
        )
        row = await result.fetchone()
        await conn.commit()
    return float(row[0])


async def assign_tags(paper_id: str, score: float) -> tuple[str, list[str]]:
    """Map score to status + tags and persist. Returns (status, tags)."""
    if score >= 0.75:
        status = "verified"
        tags = ["verified"]
    elif score <= 0.35:
        status = "disputed"
        tags = ["disputed"]
    else:
        status = "preliminary"
        tags = ["preliminary"]

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE papers SET status = %s, tags = %s, updated_at = NOW() WHERE id = %s",
            (status, tags, paper_id),
        )
        await conn.commit()

    return status, tags
