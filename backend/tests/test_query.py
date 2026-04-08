from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient, ASGITransport

from backend.main import app


def _mock_edge(fact: str, name: str = "relation") -> MagicMock:
    edge = MagicMock()
    edge.fact = fact
    edge.name = name
    return edge


async def test_query_returns_200():
    mock_results = [_mock_edge("Transformers outperform RNNs on long sequences.")]
    mock_llm = MagicMock()
    mock_llm.choices = [MagicMock(message=MagicMock(content="Transformers outperform RNNs."))]

    with patch("backend.api.query.get_graphiti") as mock_g, \
         patch("backend.api.query.acompletion", new=AsyncMock(return_value=mock_llm)):
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=mock_results)
        mock_g.return_value = mock_graphiti

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/query", json={"query": "How do transformers compare to RNNs?"})

    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "How do transformers compare to RNNs?"
    assert "answer" in data
    assert isinstance(data["sources"], list)


async def test_query_empty_results_returns_no_research_found():
    with patch("backend.api.query.get_graphiti") as mock_g:
        mock_graphiti = AsyncMock()
        mock_graphiti.search = AsyncMock(return_value=[])
        mock_g.return_value = mock_graphiti

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/query", json={"query": "Something with no results"})

    assert response.status_code == 200
    assert "No relevant research" in response.json()["answer"]


async def test_query_missing_query_field_returns_422():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/query", json={})
    assert response.status_code == 422


async def test_query_graphiti_failure_returns_503():
    with patch("backend.api.query.get_graphiti") as mock_g:
        mock_g.side_effect = Exception("Neo4j down")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/query", json={"query": "anything"})

    assert response.status_code == 503
