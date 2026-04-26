from unittest.mock import AsyncMock, patch

from backend.agents.adversarial import AdversarialAgent
from backend.agents.base import AgentError

PAPER = dict(title="T", hypothesis="H", methodology="M", findings="F", domain="d")


async def test_adversarial_returns_challenges():
    agent = AdversarialAgent()
    mock = {
        "challenges": ["Small sample size", "Correlation not causation"],
        "confidence_delta": -0.1,
        "reasoning": "Several methodological issues.",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert isinstance(result["challenges"], list)
    assert len(result["challenges"]) > 0
    assert result["confidence_delta"] <= 0.05
    assert "reasoning" in result


async def test_adversarial_clamps_positive_delta():
    agent = AdversarialAgent()
    mock = {
        "challenges": [],
        "confidence_delta": 0.9,
        "reasoning": "Surprisingly solid.",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["confidence_delta"] <= 0.05


async def test_adversarial_clamps_negative_delta():
    agent = AdversarialAgent()
    mock = {
        "challenges": ["Everything is wrong"],
        "confidence_delta": -99.0,
        "reasoning": "Terrible.",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["confidence_delta"] >= -0.2


async def test_adversarial_handles_json_error_gracefully():
    agent = AdversarialAgent()
    with patch.object(
        agent, "_call_llm_json", new=AsyncMock(side_effect=AgentError("bad json"))
    ):
        result = await agent.run(paper_id="abc", **PAPER)
    assert "challenges" in result
    assert "confidence_delta" in result
    assert result["confidence_delta"] <= 0.05


async def test_adversarial_wraps_non_list_challenges():
    agent = AdversarialAgent()
    mock = {
        "challenges": "just one problem",
        "confidence_delta": -0.05,
        "reasoning": "ok",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert isinstance(result["challenges"], list)
