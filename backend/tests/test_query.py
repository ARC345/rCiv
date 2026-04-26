from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient, ASGITransport

from backend.main import app


def _mock_edge(fact: str, name: str = "relation") -> MagicMock:
    edge = MagicMock()
    edge.fact = fact
    edge.name = name
    return edge


def _mock_pool_no_claims():
    """Mock pool that returns no claims rows."""
    conn = AsyncMock()
    result = AsyncMock()
    result.fetchall = AsyncMock(return_value=[])
    conn.execute = AsyncMock(return_value=result)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool


def _mock_pool_with_claims():
    """Mock pool that returns one claim row."""
    import datetime

    row = (
        "00000000-0000-0000-0000-000000000002",
        "00000000-0000-0000-0000-000000000001",
        "Transformers outperform RNNs",
        "empirical",
        0.7,
        "verified",
        datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
    )
    conn = AsyncMock()
    result = AsyncMock()
    result.fetchall = AsyncMock(return_value=[row])
    conn.execute = AsyncMock(return_value=result)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = AsyncMock()
    pool.connection = MagicMock(return_value=cm)
    return pool


async def test_query_returns_200():
    mock_results = [_mock_edge("Transformers outperform RNNs on long sequences.")]
    mock_llm = MagicMock()
    mock_llm.choices = [
        MagicMock(message=MagicMock(content="Transformers outperform RNNs."))
    ]

    with (
        patch("backend.api.query.get_graphiti") as mock_g,
        patch("backend.api.query.acompletion", new=AsyncMock(return_value=mock_llm)),
        patch("backend.api.query.get_pool", return_value=_mock_pool_no_claims()),
    ):
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=mock_results)
        mock_g.return_value = mock_graphiti

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/query", json={"query": "How do transformers compare to RNNs?"}
            )

    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "How do transformers compare to RNNs?"
    assert "answer" in data
    assert isinstance(data["sources"], list)


async def test_query_response_includes_ranked_claims_field():
    mock_results = [_mock_edge("Transformers outperform RNNs on long sequences.")]
    mock_llm = MagicMock()
    mock_llm.choices = [
        MagicMock(message=MagicMock(content="Transformers are better."))
    ]

    with (
        patch("backend.api.query.get_graphiti") as mock_g,
        patch("backend.api.query.acompletion", new=AsyncMock(return_value=mock_llm)),
        patch("backend.api.query.get_pool", return_value=_mock_pool_no_claims()),
    ):
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=mock_results)
        mock_g.return_value = mock_graphiti

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/query", json={"query": "transformers"})

    assert "ranked_claims" in response.json()
    assert isinstance(response.json()["ranked_claims"], list)


async def test_query_ranked_claims_have_rank_score():
    mock_results = [_mock_edge("Transformers outperform RNNs.")]
    mock_llm = MagicMock()
    mock_llm.choices = [MagicMock(message=MagicMock(content="Yes."))]

    with (
        patch("backend.api.query.get_graphiti") as mock_g,
        patch("backend.api.query.acompletion", new=AsyncMock(return_value=mock_llm)),
        patch("backend.api.query.get_pool", return_value=_mock_pool_with_claims()),
    ):
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=mock_results)
        mock_g.return_value = mock_graphiti

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/query", json={"query": "transformers"})

    claims = response.json()["ranked_claims"]
    assert len(claims) == 1
    assert "rank_score" in claims[0]
    assert claims[0]["rank_score"] > 0


async def test_query_empty_results_returns_no_research_found():
    with patch("backend.api.query.get_graphiti") as mock_g:
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=[])
        mock_g.return_value = mock_graphiti

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/query", json={"query": "Something with no results"}
            )

    assert response.status_code == 200
    data = response.json()
    assert "No relevant research" in data["answer"]
    assert data["ranked_claims"] == []


async def test_query_missing_query_field_returns_422():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/query", json={})
    assert response.status_code == 422


async def test_query_graphiti_failure_returns_503():
    with patch("backend.api.query.get_graphiti") as mock_g:
        mock_g.side_effect = Exception("Neo4j down")

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/query", json={"query": "anything"})

    assert response.status_code == 503
