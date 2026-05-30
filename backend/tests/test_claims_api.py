"""
Tests for GET /claims, GET /claims/{id}, POST /claims endpoints.
Unit tests mock the DB pool; integration tests use db_conn fixture.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient, ASGITransport

from backend.main import app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PAPER_PAYLOAD = {
    "title": "Attention Is All You Need",
    "hypothesis": "Self-attention replaces recurrence",
    "methodology": "Transformer architecture with multi-head attention",
    "findings": "BLEU 28.4 on WMT 2014 English-to-German",
    "domain": "cs.AI",
}

_CLAIM_PAYLOAD = {
    "paper_id": "00000000-0000-0000-0000-000000000001",
    "text": "Self-attention scales quadratically with sequence length",
    "claim_type": "empirical",
}

_CLAIM_ROW = (
    "00000000-0000-0000-0000-000000000002",  # id
    "00000000-0000-0000-0000-000000000001",  # paper_id
    "Self-attention scales quadratically with sequence length",  # text
    "empirical",  # claim_type
    0.3,  # confidence_score
    "preliminary",  # status
    None,  # graphiti_node_uuid
    __import__("datetime").datetime(
        2026, 4, 12, tzinfo=__import__("datetime").timezone.utc
    ),  # created_at
    __import__("datetime").datetime(
        2026, 4, 12, tzinfo=__import__("datetime").timezone.utc
    ),  # updated_at
)


def _make_pool_mock(fetchone_return=None, fetchall_return=None, count=0):
    """Return a mock pool whose execute().fetchone() / fetchall() return the given values."""
    conn = AsyncMock()
    count_result = AsyncMock()
    count_result.fetchone = AsyncMock(return_value=(count,))
    rows_result = AsyncMock()
    rows_result.fetchone = AsyncMock(return_value=fetchone_return)
    rows_result.fetchall = AsyncMock(return_value=fetchall_return or [])

    execute_calls = [count_result, rows_result]
    conn.execute = AsyncMock(side_effect=execute_calls)

    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)

    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool


# ---------------------------------------------------------------------------
# GET /claims
# ---------------------------------------------------------------------------


async def test_list_claims_returns_200():
    pool = _make_pool_mock(fetchall_return=[_CLAIM_ROW], count=1)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims")
    assert response.status_code == 200


async def test_list_claims_response_shape():
    pool = _make_pool_mock(fetchall_return=[_CLAIM_ROW], count=1)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims")
    data = response.json()
    assert "items" in data
    assert "total" in data
    assert data["total"] == 1
    assert len(data["items"]) == 1


async def test_list_claims_item_fields():
    pool = _make_pool_mock(fetchall_return=[_CLAIM_ROW], count=1)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims")
    item = response.json()["items"][0]
    assert item["claim_type"] == "empirical"
    assert item["status"] == "preliminary"
    assert item["confidence_score"] == 0.3


async def test_list_claims_empty_returns_zero_total():
    pool = _make_pool_mock(fetchall_return=[], count=0)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims")
    assert response.json()["total"] == 0


async def test_list_claims_db_error_returns_500():
    pool = AsyncMock()
    pool.connection.side_effect = Exception("DB down")
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims")
    assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /claims/{id}
# ---------------------------------------------------------------------------


async def test_get_claim_returns_200():
    conn = AsyncMock()
    result = AsyncMock()
    result.fetchone = AsyncMock(return_value=_CLAIM_ROW)
    conn.execute = AsyncMock(return_value=result)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/claims/{_CLAIM_ROW[0]}")
    assert response.status_code == 200


async def test_get_claim_404_for_unknown_id():
    conn = AsyncMock()
    result = AsyncMock()
    result.fetchone = AsyncMock(return_value=None)
    conn.execute = AsyncMock(return_value=result)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/claims/00000000-0000-0000-0000-000000000099")
    assert response.status_code == 404


async def test_get_claim_response_fields():
    conn = AsyncMock()
    result = AsyncMock()
    result.fetchone = AsyncMock(return_value=_CLAIM_ROW)
    conn.execute = AsyncMock(return_value=result)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/claims/{_CLAIM_ROW[0]}")
    data = response.json()
    assert data["id"] == str(_CLAIM_ROW[0])
    assert data["text"] == _CLAIM_ROW[2]
    assert data["claim_type"] == "empirical"


# ---------------------------------------------------------------------------
# POST /claims
# ---------------------------------------------------------------------------


async def _post_claim_mock(fetchone_return):
    """Helper: mock pool for POST /claims — paper exists check + insert."""
    paper_check = AsyncMock()
    paper_check.fetchone = AsyncMock(
        return_value=("00000000-0000-0000-0000-000000000001",)
    )
    insert_result = AsyncMock()
    insert_result.fetchone = AsyncMock(return_value=fetchone_return)
    conn = AsyncMock()
    conn.execute = AsyncMock(side_effect=[paper_check, insert_result])
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool


async def test_submit_claim_returns_201():
    pool = await _post_claim_mock(_CLAIM_ROW)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/claims", json=_CLAIM_PAYLOAD)
    assert response.status_code == 201


async def test_submit_claim_response_has_all_fields():
    pool = await _post_claim_mock(_CLAIM_ROW)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/claims", json=_CLAIM_PAYLOAD)
    data = response.json()
    for field in (
        "id",
        "paper_id",
        "text",
        "claim_type",
        "confidence_score",
        "status",
        "created_at",
        "updated_at",
    ):
        assert field in data, f"missing field: {field}"


async def test_submit_claim_invalid_type_returns_422():
    payload = {**_CLAIM_PAYLOAD, "claim_type": "bogus"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/claims", json=payload)
    assert response.status_code == 422


async def test_submit_claim_missing_required_field_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/claims", json={"text": "some claim"})
    assert response.status_code == 422


async def test_submit_claim_paper_not_found_returns_404():
    paper_check = AsyncMock()
    paper_check.fetchone = AsyncMock(return_value=None)
    conn = AsyncMock()
    conn.execute = AsyncMock(return_value=paper_check)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)

    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/claims", json=_CLAIM_PAYLOAD)
    assert response.status_code == 404


async def test_submit_claim_uses_default_confidence_for_type():
    """POST without explicit confidence_score should use type-based default."""
    pool = await _post_claim_mock(_CLAIM_ROW)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/claims", json=_CLAIM_PAYLOAD)
    assert response.status_code == 201
    # empirical default is 0.3
    assert response.json()["confidence_score"] == pytest.approx(0.3, abs=0.01)


# ---------------------------------------------------------------------------
# Integration tests (require live DB)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_submit_and_get_claim_roundtrip(db_conn):
    # First create a paper
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        paper_resp = await client.post("/papers", json=_PAPER_PAYLOAD)
    assert paper_resp.status_code == 201
    paper_id = paper_resp.json()["id"]

    payload = {
        "paper_id": paper_id,
        "text": "Self-attention scales quadratically with sequence length",
        "claim_type": "empirical",
    }

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        post_resp = await client.post("/claims", json=payload)
    assert post_resp.status_code == 201
    claim_id = post_resp.json()["id"]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        get_resp = await client.get(f"/claims/{claim_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["text"] == payload["text"]


@pytest.mark.asyncio
async def test_list_claims_filters_by_paper_id(db_conn):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        paper_resp = await client.post("/papers", json=_PAPER_PAYLOAD)
    paper_id = paper_resp.json()["id"]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await client.post(
            "/claims",
            json={
                "paper_id": paper_id,
                "text": "Transformers outperform LSTMs on machine translation",
                "claim_type": "empirical",
            },
        )
        list_resp = await client.get(f"/claims?paper_id={paper_id}")

    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert all(item["paper_id"] == paper_id for item in items)


# ---------------------------------------------------------------------------
# POST /claims/{claim_id}/evaluate
# ---------------------------------------------------------------------------


def _make_evaluate_mocks(claim_exists=True):
    """Set up mocks for the evaluate endpoint and return (pool, claim_row).

    Builds a pool mock that returns:
      1. claim lookup -> (confidence, paper_id)
      2. status lookup -> (status,)
    Also patches update_claim_confidence and derive_and_persist_paper_confidence.
    """
    claim_row = (
        "00000000-0000-0000-0000-000000000002",
        "00000000-0000-0000-0000-000000000001",
        "My claim text",
        "empirical",
        0.3,
        "preliminary",
        None,
        __import__("datetime").datetime(
            2026, 4, 12, tzinfo=__import__("datetime").timezone.utc
        ),
        __import__("datetime").datetime(
            2026, 4, 12, tzinfo=__import__("datetime").timezone.utc
        ),
    )

    conn = AsyncMock()

    def _execute_side_effect(*args):
        sql = args[0]
        result_mock = AsyncMock()
        if "SELECT confidence_score, paper_id" in sql:
            if claim_exists:
                result_mock.fetchone = AsyncMock(
                    return_value=(claim_row[4], claim_row[1])
                )
            else:
                result_mock.fetchone = AsyncMock(return_value=None)
        elif "SELECT status FROM claims" in sql:
            result_mock.fetchone = AsyncMock(return_value=("verified",))
        else:
            result_mock.fetchone = AsyncMock(return_value=claim_row)
        return result_mock

    conn.execute = AsyncMock(side_effect=_execute_side_effect)

    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)

    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool, claim_row


async def test_evaluate_claim_support_returns_200():
    pool, _ = _make_evaluate_mocks()
    with (
        patch("backend.api.claims.get_pool", return_value=pool),
        patch(
            "backend.scoring.confidence.update_claim_confidence",
            new=AsyncMock(return_value=0.35),
        ),
        patch(
            "backend.scoring.confidence.derive_and_persist_paper_confidence",
            new=AsyncMock(return_value=0.5),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={"stance": "supports", "weight": 1.0, "source_id": "court"},
            )
    assert response.status_code == 200


async def test_evaluate_claim_response_shape():
    pool, _ = _make_evaluate_mocks()
    with (
        patch("backend.api.claims.get_pool", return_value=pool),
        patch(
            "backend.scoring.confidence.update_claim_confidence",
            new=AsyncMock(return_value=0.35),
        ),
        patch(
            "backend.scoring.confidence.derive_and_persist_paper_confidence",
            new=AsyncMock(return_value=0.5),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={"stance": "supports", "weight": 0.8},
            )
    data = response.json()
    for field in (
        "claim_id",
        "stance",
        "weight",
        "previous_score",
        "new_score",
        "new_status",
        "paper_id",
        "paper_confidence",
    ):
        assert field in data, f"missing field: {field}"
    assert data["previous_score"] == 0.3
    assert data["new_score"] == 0.35
    assert data["paper_confidence"] == 0.5


async def test_evaluate_claim_contradicts_lowers_score():
    pool, _ = _make_evaluate_mocks()
    with (
        patch("backend.api.claims.get_pool", return_value=pool),
        patch(
            "backend.scoring.confidence.update_claim_confidence",
            new=AsyncMock(return_value=0.25),
        ),
        patch(
            "backend.scoring.confidence.derive_and_persist_paper_confidence",
            new=AsyncMock(return_value=0.4),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={"stance": "contradicts", "weight": 0.7},
            )
    assert response.status_code == 200
    assert response.json()["new_score"] < response.json()["previous_score"]


async def test_evaluate_claim_invalid_stance_returns_422():
    pool, _ = _make_evaluate_mocks()
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={"stance": "invalid", "weight": 0.5},
            )
    assert response.status_code == 422


async def test_evaluate_claim_invalid_weight_returns_422():
    pool, _ = _make_evaluate_mocks()
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={"stance": "supports", "weight": 1.5},
            )
    assert response.status_code == 422


async def test_evaluate_claim_not_found_returns_404():
    pool, _ = _make_evaluate_mocks(claim_exists=False)
    with patch("backend.api.claims.get_pool", return_value=pool):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000099/evaluate",
                json={"stance": "supports", "weight": 0.5},
            )
    assert response.status_code == 404


async def test_evaluate_claim_uses_default_stance_and_weight():
    """Defaults: stance='supports', weight=0.5, source_id='agent'."""
    pool, _ = _make_evaluate_mocks()
    with (
        patch("backend.api.claims.get_pool", return_value=pool),
        patch(
            "backend.scoring.confidence.update_claim_confidence",
            new=AsyncMock(return_value=0.35),
        ) as mock_update,
        patch(
            "backend.scoring.confidence.derive_and_persist_paper_confidence",
            new=AsyncMock(return_value=0.5),
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/claims/00000000-0000-0000-0000-000000000002/evaluate",
                json={},
            )
    assert response.status_code == 200
    mock_update.assert_called_once()
    kwargs = mock_update.call_args.kwargs
    assert kwargs["stance"] == "supports"
    assert kwargs["weight"] == 0.5
    assert kwargs["source_id"] == "agent"


@pytest.mark.asyncio
async def test_evaluate_claim_integration(db_conn):
    """End-to-end: submit claim, evaluate it, verify score changes."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Create paper
        paper_resp = await client.post("/papers", json=_PAPER_PAYLOAD)
    assert paper_resp.status_code == 201
    paper_id = paper_resp.json()["id"]

    # Create claim
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        claim_resp = await client.post(
            "/claims",
            json={
                "paper_id": paper_id,
                "text": "Self-attention scales quadratically",
                "claim_type": "empirical",
            },
        )
    assert claim_resp.status_code == 201
    claim_id = claim_resp.json()["id"]
    assert claim_resp.json()["confidence_score"] == pytest.approx(0.3, abs=0.01)

    # Evaluate — support with full weight, should increase score
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        eval_resp = await client.post(
            f"/claims/{claim_id}/evaluate",
            json={"stance": "supports", "weight": 1.0, "source_id": "test-agent"},
        )
    assert eval_resp.status_code == 200
    data = eval_resp.json()
    assert data["claim_id"] == claim_id
    assert data["paper_id"] == paper_id
    assert data["previous_score"] == pytest.approx(0.3, abs=0.01)
    assert data["new_score"] > data["previous_score"]
    assert data["new_status"] in ("preliminary", "verified")

    # Verify persisted
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        get_resp = await client.get(f"/claims/{claim_id}")
    assert get_resp.json()["confidence_score"] == data["new_score"]

