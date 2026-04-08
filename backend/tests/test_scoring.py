import pytest

from backend.db.postgres import get_pool
from backend.scoring.confidence import assign_tags, update_confidence


async def _insert_paper(title: str = "Scoring Test") -> str:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "INSERT INTO papers (title, hypothesis, methodology, findings, domain) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (title, "H", "M", "F", "testing"),
        )
        row = await result.fetchone()
        await conn.commit()
    return str(row[0])


async def test_update_confidence_increases_score():
    paper_id = await _insert_paper("Increase Test")
    new_score = await update_confidence(paper_id, 0.2)
    assert new_score == pytest.approx(0.7, abs=0.01)  # 0.5 + 0.2


async def test_update_confidence_decreases_score():
    paper_id = await _insert_paper("Decrease Test")
    new_score = await update_confidence(paper_id, -0.1)
    assert new_score == pytest.approx(0.4, abs=0.01)  # 0.5 - 0.1


async def test_update_confidence_clamps_at_max():
    paper_id = await _insert_paper("Max Clamp Test")
    new_score = await update_confidence(paper_id, 1.0)
    assert new_score <= 0.95


async def test_update_confidence_clamps_at_min():
    paper_id = await _insert_paper("Min Clamp Test")
    new_score = await update_confidence(paper_id, -1.0)
    assert new_score >= 0.1


async def test_assign_tags_verified():
    paper_id = await _insert_paper("Verified Test")
    status, tags = await assign_tags(paper_id, 0.8)
    assert status == "verified"
    assert "verified" in tags


async def test_assign_tags_disputed():
    paper_id = await _insert_paper("Disputed Test")
    status, tags = await assign_tags(paper_id, 0.2)
    assert status == "disputed"
    assert "disputed" in tags


async def test_assign_tags_preliminary():
    paper_id = await _insert_paper("Preliminary Test")
    status, tags = await assign_tags(paper_id, 0.5)
    assert status == "preliminary"
    assert "preliminary" in tags


async def test_assign_tags_boundary_verified():
    paper_id = await _insert_paper("Boundary Verified")
    status, tags = await assign_tags(paper_id, 0.75)
    assert status == "verified"


async def test_assign_tags_boundary_disputed():
    paper_id = await _insert_paper("Boundary Disputed")
    status, tags = await assign_tags(paper_id, 0.35)
    assert status == "disputed"
