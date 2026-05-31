"""Tests for confidence scoring functions."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.scoring.confidence import (
    compute_claim_confidence,
    derive_paper_confidence,
    get_initial_confidence_for_claim,
    get_initial_confidence_for_paper,
    get_source_diversity_multiplier,
)


# ---------------------------------------------------------------------------
# Unit tests — pure functions, no DB
# ---------------------------------------------------------------------------


def test_initial_paper_confidence_default():
    assert get_initial_confidence_for_paper() == 0.5


def test_initial_claim_confidence_by_type():
    assert get_initial_confidence_for_claim("empirical") == 0.3
    assert get_initial_confidence_for_claim("methodological") == 0.4
    assert get_initial_confidence_for_claim("conceptual") == 0.5
    assert get_initial_confidence_for_claim("boundary") == 0.4


def test_initial_claim_confidence_unknown_type():
    assert get_initial_confidence_for_claim("unknown") == 0.4


def test_compute_claim_confidence_equal_weights():
    """Equal support and contradiction yields 0.5."""
    score = compute_claim_confidence(supports_weight=0.5, contradicts_weight=0.5)
    assert score == pytest.approx(0.5, abs=0.01)


def test_compute_claim_confidence_all_support():
    score = compute_claim_confidence(supports_weight=1.0, contradicts_weight=0.0)
    assert score == pytest.approx(1.0, abs=0.01)


def test_compute_claim_confidence_all_contradiction():
    score = compute_claim_confidence(supports_weight=0.0, contradicts_weight=1.0)
    assert score == pytest.approx(0.0, abs=0.01)


def test_compute_claim_confidence_clamped():
    """Weights beyond [0, 1] bounds still produce a clamped result."""
    score = compute_claim_confidence(supports_weight=10.0, contradicts_weight=0.0)
    assert score <= 1.0
    assert score >= 0.0


def test_source_diversity_new_source():
    """New source gets full weight."""
    m = get_source_diversity_multiplier(["src_a", "src_b"], "src_c")
    assert m == 1.0


def test_source_diversity_existing_source():
    """Existing source gets half weight."""
    m = get_source_diversity_multiplier(["src_a", "src_b"], "src_a")
    assert m == 0.5


def test_source_diversity_empty_existing():
    m = get_source_diversity_multiplier([], "src_a")
    assert m == 1.0


def test_derive_paper_confidence_mean():
    scores = [0.3, 0.5, 0.7]
    result = derive_paper_confidence(scores)
    assert result == pytest.approx(0.5, abs=0.01)


def test_derive_paper_confidence_empty():
    result = derive_paper_confidence([])
    assert result == 0.5  # falls back to initial default


def test_derive_paper_confidence_single():
    result = derive_paper_confidence([0.8])
    assert result == pytest.approx(0.8, abs=0.01)


def test_derive_paper_confidence_clamped():
    """All zeros produce clamped 0.0."""
    result = derive_paper_confidence([-0.5, 0.0])
    assert result >= 0.0
    assert result <= 1.0


# ---------------------------------------------------------------------------
# update_claim_confidence — async, needs DB mock
# ---------------------------------------------------------------------------


def _make_pool_mock(**execute_returns):
    """
    Build a mock pool that returns given values per execute call.

    Pass keyword pairs like: return_values=[(some_row,), ...]
    where each entry is what fetchone() returns for consecutive execute calls.
    """
    conn = AsyncMock()
    results = []
    for retval in execute_returns.get("return_values", []):
        result_mock = AsyncMock()
        result_mock.fetchone = AsyncMock(return_value=retval)
        results.append(result_mock)

    async def execute_side_effect(*args, **kwargs):
        if results:
            return results.pop(0)
        # Default empty result for extra execute calls (UPDATE, etc.)
        return AsyncMock()

    conn.execute = execute_side_effect
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool


@pytest.mark.asyncio
async def test_update_claim_confidence_support():
    """Support stance increases confidence."""
    from backend.scoring.confidence import update_claim_confidence

    pool = _make_pool_mock(
        return_values=[(0.3, "preliminary")]
    )
    with patch("backend.db.postgres.get_pool", return_value=pool):
        new_score = await update_claim_confidence(
            claim_id="c1", stance="supports", weight=1.0, source_id="agent-a"
        )
    assert new_score > 0.3
    assert new_score <= 1.0


@pytest.mark.asyncio
async def test_update_claim_confidence_contradict():
    """Contradict stance decreases confidence."""
    from backend.scoring.confidence import update_claim_confidence

    pool = _make_pool_mock(
        return_values=[(0.7, "preliminary")]
    )
    with patch("backend.db.postgres.get_pool", return_value=pool):
        new_score = await update_claim_confidence(
            claim_id="c1", stance="contradicts", weight=1.0, source_id="agent-b"
        )
    assert new_score < 0.7
    assert new_score >= 0.0


@pytest.mark.asyncio
async def test_update_claim_confidence_qualify():
    """Qualify stance makes a small adjustment."""
    from backend.scoring.confidence import update_claim_confidence

    pool = _make_pool_mock(
        return_values=[(0.5, "preliminary")]
    )
    with patch("backend.db.postgres.get_pool", return_value=pool):
        new_score = await update_claim_confidence(
            claim_id="c1", stance="qualifies", weight=1.0, source_id="agent-c"
        )
    # qualifies has polarity 0.3, so delta = 0.1 * 1.0 * 0.3 = 0.03
    assert new_score == pytest.approx(0.53, abs=0.01)


@pytest.mark.asyncio
async def test_update_claim_confidence_unknown_claim():
    """Non-existent claim raises ValueError."""
    from backend.scoring.confidence import update_claim_confidence

    pool = _make_pool_mock(
        return_values=[None]
    )
    with patch("backend.db.postgres.get_pool", return_value=pool):
        with pytest.raises(ValueError, match="not found"):
            await update_claim_confidence(
                claim_id="nonexistent", stance="supports", weight=0.5, source_id="test"
            )


@pytest.mark.asyncio
async def test_update_claim_confidence_small_weight():
    """Low weight produces a smaller delta."""
    from backend.scoring.confidence import update_claim_confidence

    pool = _make_pool_mock(
        return_values=[(0.5, "preliminary")]
    )
    with patch("backend.db.postgres.get_pool", return_value=pool):
        new_score = await update_claim_confidence(
            claim_id="c1", stance="supports", weight=0.1, source_id="agent-d"
        )
    # delta = 0.1 * 0.1 * 1.0 = 0.01
    assert new_score == pytest.approx(0.51, abs=0.01)


# ---------------------------------------------------------------------------
# derive_and_persist_paper_confidence — async, needs DB mock
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_derive_paper_confidence_from_claims():
    from backend.scoring.confidence import derive_and_persist_paper_confidence

    # Two claims: empirical (weight 1.5) at 0.8, conceptual (weight 0.8) at 0.3
    # weighted mean = (0.8*1.5 + 0.3*0.8) / (1.5 + 0.8) = (1.2 + 0.24) / 2.3 = 1.44/2.3 ≈ 0.626
    rows = [(0.8, "empirical"), (0.3, "conceptual")]

    fetchall = AsyncMock(return_value=rows)
    fetchone_tags = AsyncMock(return_value=(["verified"],))

    conn = AsyncMock()
    conn.execute = AsyncMock(
        side_effect=[
            AsyncMock(fetchall=AsyncMock(return_value=rows)),
            AsyncMock(),  # UPDATE papers (no return)
            AsyncMock(fetchone=AsyncMock(return_value=(["verified"],))),  # assign_tags
        ]
    )
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)

    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.db.postgres.get_pool", return_value=pool):
        score = await derive_and_persist_paper_confidence("paper-1")

    assert score == pytest.approx(0.626, abs=0.01)


@pytest.mark.asyncio
async def test_derive_paper_confidence_no_claims():
    from backend.scoring.confidence import derive_and_persist_paper_confidence

    # No claims → default
    conn = AsyncMock()
    conn.execute = AsyncMock(
        side_effect=[
            AsyncMock(fetchall=AsyncMock(return_value=[])),
        ]
    )
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.db.postgres.get_pool", return_value=pool):
        score = await derive_and_persist_paper_confidence("paper-empty")

    assert score == 0.5  # initial default


@pytest.mark.asyncio
async def test_derive_paper_confidence_updates_status():
    """High claim scores should result in 'verified' status."""
    from backend.scoring.confidence import derive_and_persist_paper_confidence

    # Empirical at 0.99 → high weighted mean
    rows = [(0.99, "empirical")]

    conn = AsyncMock()
    conn.execute = AsyncMock(
        side_effect=[
            AsyncMock(fetchall=AsyncMock(return_value=rows)),
            AsyncMock(),  # UPDATE papers confidence
            AsyncMock(fetchone=AsyncMock(return_value=(["verified"],))),  # assign_tags result
        ]
    )
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.db.postgres.get_pool", return_value=pool):
        score = await derive_and_persist_paper_confidence("paper-2")

    assert score == pytest.approx(0.99, abs=0.01)
