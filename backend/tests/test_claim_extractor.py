import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.claim_extractor import ClaimExtractorAgent


@pytest.fixture
def agent():
    return ClaimExtractorAgent()


@pytest.mark.asyncio
async def test_returns_list_of_claims(agent):
    mock_response = {
        "claims": [
            {
                "text": "Self-attention scales quadratically with sequence length",
                "type": "empirical",
                "stance": "supports",
            },
            {
                "text": "Sparse attention reduces complexity to O(n log n)",
                "type": "methodological",
                "stance": "supports",
            },
        ]
    }
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)
    ):
        result = await agent.run(
            paper_id="test-id",
            title="Efficient Transformers",
            hypothesis="Sparse attention is more efficient",
            methodology="Compare FLOPs across attention variants",
            findings="Sparse attention reduces FLOPs by 40%",
            domain="cs.AI",
        )
    assert isinstance(result, list)
    assert len(result) == 2
    assert (
        result[0]["text"] == "Self-attention scales quadratically with sequence length"
    )
    assert result[0]["type"] == "empirical"
    assert result[0]["stance"] == "supports"


@pytest.mark.asyncio
async def test_filters_invalid_claim_types(agent):
    mock_response = {
        "claims": [
            {"text": "Valid claim", "type": "empirical", "stance": "supports"},
            {"text": "Bad type claim", "type": "unknown_type", "stance": "supports"},
        ]
    }
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)
    ):
        result = await agent.run(
            paper_id="test-id",
            title="T",
            hypothesis="H",
            methodology="M",
            findings="F",
            domain="cs.AI",
        )
    assert len(result) == 1
    assert result[0]["text"] == "Valid claim"


@pytest.mark.asyncio
async def test_filters_invalid_stances(agent):
    mock_response = {
        "claims": [
            {"text": "Valid claim", "type": "conceptual", "stance": "supports"},
            {"text": "Bad stance", "type": "conceptual", "stance": "maybe"},
        ]
    }
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)
    ):
        result = await agent.run(
            paper_id="test-id",
            title="T",
            hypothesis="H",
            methodology="M",
            findings="F",
            domain="cs.AI",
        )
    assert len(result) == 1


@pytest.mark.asyncio
async def test_handles_empty_claims(agent):
    mock_response = {"claims": []}
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)
    ):
        result = await agent.run(
            paper_id="test-id",
            title="T",
            hypothesis="H",
            methodology="M",
            findings="F",
            domain="cs.AI",
        )
    assert result == []


@pytest.mark.asyncio
async def test_handles_malformed_llm_response(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        result = await agent.run(
            paper_id="test-id",
            title="T",
            hypothesis="H",
            methodology="M",
            findings="F",
            domain="cs.AI",
        )
    assert result == []
