import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.base import LLMUnavailableError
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


async def test_source_context_included_when_provided(agent):
    mock = AsyncMock(return_value={"stance": "supports"})
    with patch.object(agent, "_call_llm_json", new=mock):
        await agent.run(
            claim_a="A",
            claim_b="B",
            source_a="Attention Is All You Need — https://arxiv.org/abs/1706.03762",
            source_b="BERT — https://arxiv.org/abs/1810.04805",
        )
    user_prompt = mock.await_args.args[1]
    assert "Attention Is All You Need" in user_prompt
    assert "BERT" in user_prompt


async def test_no_source_context_omitted(agent):
    mock = AsyncMock(return_value={"stance": "supports"})
    with patch.object(agent, "_call_llm_json", new=mock):
        await agent.run(claim_a="A", claim_b="B")
    user_prompt = mock.await_args.args[1]
    assert "Source" not in user_prompt


async def test_llm_outage_raises(agent):
    """An outage must cause a retry, not a silent 'unrelated'."""
    with patch(
        "backend.agents.base.acompletion", new=AsyncMock(side_effect=OSError("down"))
    ):
        with pytest.raises(LLMUnavailableError):
            await agent.run(claim_a="A", claim_b="B")
