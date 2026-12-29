import pytest
from unittest.mock import AsyncMock, patch

from backend.agents.base import LLMUnavailableError
from backend.agents.merge_confirm import MergeConfirmAgent
from backend.config import settings


@pytest.fixture
def agent():
    return MergeConfirmAgent()


def test_uses_dedicated_model(agent):
    assert agent.model == settings.merge_confirm_model
    assert agent.model != settings.llm_model or settings.merge_confirm_model == (
        settings.llm_model
    )


async def test_confirms_equivalence(agent):
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value={"equivalent": True})
    ):
        assert await agent.run(claim_a="A", claim_b="B") is True


async def test_rejects_equivalence(agent):
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(return_value={"equivalent": False})
    ):
        assert await agent.run(claim_a="A", claim_b="B") is False


async def test_malformed_response_is_conservative_no(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        assert await agent.run(claim_a="A", claim_b="B") is False


async def test_llm_error_is_conservative_no(agent):
    """A wrong merge is silent corruption; a missed merge is visible clutter —
    any failure must come down on the no-merge side."""
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(side_effect=RuntimeError("down"))
    ):
        assert await agent.run(claim_a="A", claim_b="B") is False


async def test_source_context_in_prompt(agent):
    mock = AsyncMock(return_value={"equivalent": True})
    with patch.object(agent, "_call_llm_json", new=mock):
        await agent.run(
            claim_a="A",
            claim_b="B",
            source_a="Paper One — https://arxiv.org/abs/1",
            source_b="Paper Two — https://arxiv.org/abs/2",
        )
    user_prompt = mock.await_args.args[1]
    assert "Paper One" in user_prompt and "Paper Two" in user_prompt


async def test_llm_outage_raises(agent):
    with patch(
        "backend.agents.base.acompletion", new=AsyncMock(side_effect=OSError("down"))
    ):
        with pytest.raises(LLMUnavailableError):
            await agent.run(claim_a="A", claim_b="B")
