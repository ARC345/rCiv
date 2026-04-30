import json
import pytest
from backend.constitution.schema import ConstitutionNode, AmendmentPatch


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
