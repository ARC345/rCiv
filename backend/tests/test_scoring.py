import pytest

from backend.db.postgres import get_pool
from backend.scoring.confidence import (
    assign_tags, update_confidence,
    VERIFIED_THRESHOLD, DISPUTED_THRESHOLD, SCORE_MIN, SCORE_MAX,
)

_DEFAULT_METADATA = '{"tags": [], "rejection_reasons": [], "challenge_count": 0, "review_count": 0}'


async def _insert_paper(title: str = "Scoring Test") -> str:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "INSERT INTO papers (title, hypothesis, methodology, findings, domain, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING id",
            (title, "H", "M", "F", "testing", _DEFAULT_METADATA),
        )
        row = await result.fetchone()
        await conn.commit()
    return str(row[0])


async def test_update_confidence_increases_score():
    paper_id = await _insert_paper("Increase Test")
    new_score = await update_confidence(paper_id, 0.2)
    assert new_score == pytest.approx(0.7, abs=0.01)


async def test_update_confidence_decreases_score():
    paper_id = await _insert_paper("Decrease Test")
    new_score = await update_confidence(paper_id, -0.1)
    assert new_score == pytest.approx(0.4, abs=0.01)


async def test_update_confidence_clamps_at_max():
    paper_id = await _insert_paper("Max Clamp Test")
    new_score = await update_confidence(paper_id, 1.0)
    assert new_score <= SCORE_MAX


async def test_update_confidence_clamps_at_min():
    paper_id = await _insert_paper("Min Clamp Test")
    new_score = await update_confidence(paper_id, -1.0)
    assert new_score >= SCORE_MIN


async def test_assign_tags_verified():
    paper_id = await _insert_paper("Verified Test")
    status, tags = await assign_tags(paper_id, VERIFIED_THRESHOLD)
    assert status == "verified"
    assert "verified" not in tags  # status lives on status column, not in metadata tags


async def test_assign_tags_disputed():
    paper_id = await _insert_paper("Disputed Test")
    status, tags = await assign_tags(paper_id, DISPUTED_THRESHOLD)
    assert status == "disputed"
    assert "disputed" not in tags


async def test_assign_tags_preliminary():
    paper_id = await _insert_paper("Preliminary Test")
    status, tags = await assign_tags(paper_id, 0.5)
    assert status == "preliminary"
    assert "preliminary" not in tags


async def test_assign_tags_boundary_verified():
    paper_id = await _insert_paper("Boundary Verified")
    status, _ = await assign_tags(paper_id, VERIFIED_THRESHOLD)
    assert status == "verified"


async def test_assign_tags_boundary_disputed():
    paper_id = await _insert_paper("Boundary Disputed")
    status, _ = await assign_tags(paper_id, DISPUTED_THRESHOLD)
    assert status == "disputed"


async def test_assign_tags_preserves_non_status_tags():
    """Epistemic tags (e.g. court-ruled) must survive a status update."""
    from backend.scoring.confidence import add_tag
    paper_id = await _insert_paper("Tag Preservation Test")
    await add_tag(paper_id, "court-ruled")
    status, tags = await assign_tags(paper_id, 0.5)
    assert status == "preliminary"
    assert "court-ruled" in tags
    assert "preliminary" not in tags
