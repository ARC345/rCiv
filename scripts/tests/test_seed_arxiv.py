# scripts/tests/test_seed_arxiv.py
import pytest
from scripts.seed_arxiv import map_to_paper
from backend.tests.conftest import *  # noqa: F401,F403


def test_map_basic_fields():
    paper = {
        "arxiv_id": "2301.00001",
        "title": "Attention Is All You Need",
        "abstract": "We propose a new architecture. It works well. More details follow.",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["title"] == "Attention Is All You Need"
    assert result["findings"] == paper["abstract"]
    assert result["domain"] == "cs.AI"
    assert result["hypothesis"] == "We propose a new architecture."
    assert result["methodology"] == "See full abstract"


def test_map_hypothesis_falls_back_on_no_period():
    paper = {
        "arxiv_id": "2301.00002",
        "title": "A Paper",
        "abstract": "No period in this abstract",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["hypothesis"] == "No period in this abstract"


def test_map_metadata():
    paper = {
        "arxiv_id": "2301.00003",
        "title": "Test",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["metadata"]["tags"] == ["arxiv-seed"]
    assert result["metadata"]["arxiv_id"] == "2301.00003"
    assert result["confidence_score"] == 0.7


@pytest.mark.asyncio
async def test_insert_paper_inserts_and_returns_id(db_conn):
    from scripts.seed_arxiv import insert_paper, map_to_paper
    paper = {
        "arxiv_id": "test.00001",
        "title": "Test Paper",
        "abstract": "This is a test. More text here.",
        "domain": "cs.AI",
    }
    mapped = map_to_paper(paper)
    paper_id = await insert_paper(db_conn, paper["arxiv_id"], mapped)
    assert paper_id is not None
    result = await db_conn.execute(
        "SELECT confidence_score, metadata->>'arxiv_id' FROM papers WHERE id = %s",
        (paper_id,),
    )
    row = await result.fetchone()
    assert row[0] == pytest.approx(0.7)
    assert row[1] == "test.00001"


@pytest.mark.asyncio
async def test_insert_paper_deduplicates(db_conn):
    from scripts.seed_arxiv import insert_paper, map_to_paper
    paper = {
        "arxiv_id": "test.00002",
        "title": "Duplicate Paper",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    mapped = map_to_paper(paper)
    first = await insert_paper(db_conn, paper["arxiv_id"], mapped)
    second = await insert_paper(db_conn, paper["arxiv_id"], mapped)
    assert first is not None
    assert second is None


@pytest.mark.asyncio
async def test_paper_has_arxiv_seed_tag(db_conn):
    import json
    from scripts.seed_arxiv import insert_paper, map_to_paper
    paper = {
        "arxiv_id": "test.00003",
        "title": "Tagged Paper",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    mapped = map_to_paper(paper)
    paper_id = await insert_paper(db_conn, paper["arxiv_id"], mapped)
    result = await db_conn.execute(
        "SELECT metadata->'tags' FROM papers WHERE id = %s", (paper_id,)
    )
    row = await result.fetchone()
    tags = row[0] if isinstance(row[0], list) else json.loads(row[0])
    assert "arxiv-seed" in tags
