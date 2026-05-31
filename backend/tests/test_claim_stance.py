import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.claim_stance import ClaimStanceAgent


@pytest.fixture
def agent():
    return ClaimStanceAgent()


@pytest.mark.parametrize(
    "verdict", ["equivalent", "supports", "contradicts", "unrelated"]
)
async def test_returns_valid_verdict(agent, verdict):
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value={"stance": verdict})
    ):
        assert await agent.run(claim_a="A", claim_b="B") == verdict


async def test_invalid_verdict_defaults_unrelated(agent):
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value={"stance": "maybe"})
    ):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"


async def test_malformed_response_defaults_unrelated(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"


async def test_llm_error_defaults_unrelated(agent):
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(side_effect=RuntimeError("down"))
    ):
        assert await agent.run(claim_a="A", claim_b="B") == "unrelated"
