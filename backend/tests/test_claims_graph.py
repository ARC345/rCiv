import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.db.claims_graph import add_claim_to_graph, STANCE_TO_RELATION


def test_stance_to_relation_map():
    """All valid stances have an uppercase relation name."""
    assert "supports" in STANCE_TO_RELATION
    assert "contradicts" in STANCE_TO_RELATION
    assert "qualifies" in STANCE_TO_RELATION
    for v in STANCE_TO_RELATION.values():
        assert v == v.upper()


@pytest.mark.asyncio
async def test_add_claim_calls_add_triplet():
    """add_claim_to_graph calls graphiti.add_triplet with correct node types."""
    mock_graphiti = MagicMock()
    mock_result = MagicMock()
    mock_result.entity_edges = []
    mock_graphiti.add_triplet = AsyncMock(return_value=mock_result)

    node_uuid = await add_claim_to_graph(
        graphiti=mock_graphiti,
        paper_id="paper-123",
        paper_title="Test Paper",
        claim_text="Self-attention scales quadratically with sequence length",
        claim_type="empirical",
        stance="supports",
    )

    assert mock_graphiti.add_triplet.called
    call_args = mock_graphiti.add_triplet.call_args
    source_node, edge, target_node = call_args.args

    assert "paper-123" in source_node.name or "Test Paper" in source_node.name
    assert edge.name == "SUPPORTS"
    assert "Self-attention" in target_node.name
    assert "Claim" in target_node.labels
    assert "empirical" in target_node.labels


@pytest.mark.asyncio
async def test_contradicts_stance_creates_correct_edge():
    mock_graphiti = MagicMock()
    mock_result = MagicMock()
    mock_result.entity_edges = []
    mock_graphiti.add_triplet = AsyncMock(return_value=mock_result)

    await add_claim_to_graph(
        graphiti=mock_graphiti,
        paper_id="paper-456",
        paper_title="Counter Paper",
        claim_text="Transformers generalize compositionally",
        claim_type="conceptual",
        stance="contradicts",
    )

    _, edge, _ = mock_graphiti.add_triplet.call_args.args
    assert edge.name == "CONTRADICTS"


@pytest.mark.asyncio
async def test_returns_none_on_graphiti_failure():
    """Returns None gracefully if add_triplet raises."""
    mock_graphiti = MagicMock()
    mock_graphiti.add_triplet = AsyncMock(side_effect=Exception("Neo4j down"))

    result = await add_claim_to_graph(
        graphiti=mock_graphiti,
        paper_id="paper-789",
        paper_title="Test",
        claim_text="Some claim",
        claim_type="conceptual",
        stance="supports",
    )
    assert result is None
