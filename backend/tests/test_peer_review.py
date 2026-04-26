from unittest.mock import AsyncMock, patch

from backend.agents.peer_review import PeerReviewAgent

PAPER = dict(title="T", hypothesis="H", methodology="M", findings="F", domain="d")


async def test_peer_review_accept():
    agent = PeerReviewAgent()
    mock = {
        "verdict": "accept",
        "confidence_delta": 0.2,
        "reasoning": "Solid methodology.",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["verdict"] == "accept"
    assert 0 < result["confidence_delta"] <= 0.25
    assert "reasoning" in result


async def test_peer_review_reject():
    agent = PeerReviewAgent()
    mock = {
        "verdict": "reject",
        "confidence_delta": -0.2,
        "reasoning": "Weak evidence.",
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["verdict"] == "reject"
    assert result["confidence_delta"] < 0


async def test_peer_review_clamps_extreme_delta():
    agent = PeerReviewAgent()
    mock = {"verdict": "accept", "confidence_delta": 99.0, "reasoning": "Great."}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["confidence_delta"] <= 0.25


async def test_peer_review_unknown_verdict_defaults_to_revise():
    agent = PeerReviewAgent()
    mock = {"verdict": "maybe", "confidence_delta": 0.1, "reasoning": "Unclear."}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["verdict"] == "revise"


async def test_peer_review_missing_delta_uses_verdict_default():
    agent = PeerReviewAgent()
    mock = {"verdict": "accept", "reasoning": "Good."}  # no confidence_delta
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock)):
        result = await agent.run(paper_id="abc", **PAPER)
    assert result["confidence_delta"] == 0.15  # accept default
