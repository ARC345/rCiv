# scripts/tests/test_seed_arxiv.py
import pytest
from scripts.seed_arxiv import map_to_paper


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
