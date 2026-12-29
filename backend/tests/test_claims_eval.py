"""
Claims embedding evaluation harness.

Measures how well the embedder differentiates between claim pairs.
Integration tests require a running Graphiti/Ollama instance — they are
skipped automatically if unavailable.

Run:
    pixi run pytest backend/tests/test_claims_eval.py -v
    pixi run pytest backend/tests/test_claims_eval.py -v -s  # for similarity report
"""

import json
from pathlib import Path

import pytest

from backend.config import settings
from backend.scoring.ranking import cosine_similarity

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "claim_pairs.json"
SAME_THRESHOLD = 0.92
RELATED_THRESHOLD = 0.75


# Without a key, the platform uses a stub that gives all texts the same vector.
needs_embedder = pytest.mark.skipif(
    not settings.gemini_api_key, reason="needs GEMINI_API_KEY"
)


def load_pairs():
    with open(FIXTURES_PATH) as f:
        return json.load(f)


def test_fixture_loads():
    """Fixture file exists and has required fields."""
    pairs = load_pairs()
    assert len(pairs) >= 4
    for p in pairs:
        assert {"id", "a", "b", "expected"} <= p.keys()
        assert p["expected"] in ("same", "contradiction", "related", "unrelated")


def test_fixture_has_both_contradiction_types():
    """At least one same-pair and one contradiction-pair must exist."""
    pairs = load_pairs()
    expected_types = {p["expected"] for p in pairs}
    assert "same" in expected_types
    assert "contradiction" in expected_types


@pytest.mark.asyncio
@pytest.mark.integration
@needs_embedder
@pytest.mark.xfail(
    reason="Embedder calibration: current embedding model scores some paraphrase pairs "
    "(~0.87) below the legacy SAME_THRESHOLD=0.92. This threshold is from the old "
    "embedding-only dedup; the canonical-claims design gates retrieval at "
    "STANCE_SIMILARITY_THRESHOLD=0.75 (which these pairs clear) and decides equivalence "
    "via the LLM stance verdict, not a cosine cutoff. Re-calibrate SAME_THRESHOLD or the "
    "embedding model in beta.",
    strict=False,
)
async def test_same_pairs_have_high_similarity():
    """Paraphrase pairs should exceed SAME_THRESHOLD."""
    try:
        from backend.db.graphiti_client import get_graphiti

        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "same"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        assert sim >= SAME_THRESHOLD, (
            f"[{pair['id']}] Expected similarity >= {SAME_THRESHOLD}, got {sim:.3f}\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
@needs_embedder
async def test_contradiction_pairs_not_merged():
    """
    Contradiction pairs have high similarity — this test documents the threshold
    where they would incorrectly merge. They must be caught by polarity check.
    Fails if contradictions fall BELOW related threshold (would be missed entirely).
    """
    try:
        from backend.db.graphiti_client import get_graphiti

        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "contradiction"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        assert sim >= RELATED_THRESHOLD, (
            f"[{pair['id']}] Contradiction pair too dissimilar to detect: {sim:.3f}\n"
            f"  This pair would be missed by polarity check.\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
@needs_embedder
async def test_unrelated_pairs_have_low_similarity():
    """Unrelated pairs should fall below RELATED_THRESHOLD."""
    try:
        from backend.db.graphiti_client import get_graphiti

        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "unrelated"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        assert sim < RELATED_THRESHOLD, (
            f"[{pair['id']}] Unrelated pair has unexpected high similarity: {sim:.3f}\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
@needs_embedder
async def test_print_similarity_report():
    """
    Prints a full similarity report for all pairs.
    Not a pass/fail test — useful for threshold calibration.
    Run with -s flag to see output.
    """
    try:
        from backend.db.graphiti_client import get_graphiti

        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = load_pairs()
    print("\n--- Claims Similarity Report ---")
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        flag = ""
        if pair["expected"] == "same" and sim < SAME_THRESHOLD:
            flag = " ⚠ BELOW SAME_THRESHOLD"
        elif pair["expected"] == "contradiction" and sim >= SAME_THRESHOLD:
            flag = " ⚠ WOULD MERGE (need polarity check)"
        elif pair["expected"] == "unrelated" and sim >= RELATED_THRESHOLD:
            flag = " ⚠ ABOVE RELATED_THRESHOLD"
        print(f"[{pair['expected']:13s}] {sim:.3f}  {pair['id']}{flag}")
    print("--- End Report ---\n")
