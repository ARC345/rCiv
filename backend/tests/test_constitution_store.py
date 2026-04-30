import json
import pytest
from unittest.mock import MagicMock, AsyncMock
from backend.constitution.schema import ConstitutionNode, AmendmentPatch
from backend.constitution.store import get_current_constitution, get_all_constitutions, ingest_constitution_episode


def test_constitution_node_valid():
    node = ConstitutionNode(
        institution="hospital",
        role="Births agents into the civilization.",
        permitted_actions=["birth_agents", "query_knowledge_graph"],
        interaction_protocols={"job_board": "Reads queue before birthing."},
        amendment_tier="human",
        custom="",
    )
    assert node.institution == "hospital"
    assert "birth_agents" in node.permitted_actions


def test_constitution_node_invalid_tier():
    with pytest.raises(Exception):
        ConstitutionNode(
            institution="hospital",
            role="...",
            permitted_actions=[],
            interaction_protocols={},
            amendment_tier="invalid",
            custom="",
        )


def test_amendment_patch_valid():
    patch = AmendmentPatch(
        target_institution="hospital",
        target_field="permitted_actions",
        patch=[{"op": "add", "path": "/permitted_actions/-", "value": "suspend_agents"}],
        adoption_tier="human",
    )
    assert patch.target_institution == "hospital"


def test_amendment_patch_invalid_tier():
    with pytest.raises(Exception):
        AmendmentPatch(
            target_institution="hospital",
            target_field="permitted_actions",
            patch=[],
            adoption_tier="bad",
        )


# TODO: replace these stub tests with real Neo4j mock tests when store.py is implemented
@pytest.mark.asyncio
async def test_get_current_constitution_returns_none_stub():
    mock_graphiti = MagicMock()
    result = await get_current_constitution("hospital", mock_graphiti)
    assert result is None  # stub — real impl queries Neo4j via graphiti._driver


@pytest.mark.asyncio
async def test_get_all_constitutions_returns_empty_stub():
    mock_graphiti = MagicMock()
    result = await get_all_constitutions(mock_graphiti)
    assert result == []  # stub — real impl queries all constitution episodes


@pytest.mark.asyncio
async def test_ingest_constitution_episode_does_not_raise():
    mock_graphiti = MagicMock()
    content = {
        "institution": "hospital",
        "role": "test",
        "permitted_actions": [],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }
    # stub — real impl calls graphiti.add_episode with group_id='constitution'
    await ingest_constitution_episode("hospital", content, mock_graphiti, paper_id="p-1")
