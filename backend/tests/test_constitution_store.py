"""Tests for constitution/store.py — real (mocked) Graphiti implementation."""
import json
import pytest
from unittest.mock import MagicMock, AsyncMock
from backend.constitution.schema import ConstitutionNode, AmendmentPatch
from backend.constitution.store import (
    get_current_constitution,
    get_all_constitutions,
    ingest_constitution_episode,
)

# ── Schema tests ─────────────────────────────────────────────────────────────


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


# ── Store tests (mocked Graphiti driver) ─────────────────────────────────────


def _mock_record(name: str, content: str | None, valid_at: str = "2026-04-30T12:00:00Z"):
    """Simulate a neo4j Record returned by execute_query."""
    rec = MagicMock()
    rec.get.side_effect = lambda key: {"name": name, "content": content, "valid_at": valid_at}.get(key)
    return rec


def _make_graphiti(driver_results: list) -> MagicMock:
    """Create a mock Graphiti whose _driver.execute_query returns driver_results."""
    g = MagicMock()
    g._driver = MagicMock()
    g._driver.execute_query = AsyncMock(return_value=(driver_results, None, None))
    return g


@pytest.mark.asyncio
async def test_get_current_constitution_found():
    content = {
        "institution": "hospital",
        "role": "test role",
        "permitted_actions": ["birth_agents"],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }
    content_json = json.dumps(content)
    record = _mock_record("constitution:hospital", content_json)
    g = _make_graphiti([record])

    result = await get_current_constitution("hospital", g)
    assert result == content

    # Verify the query was sent with the right parameter
    call_args, call_kwargs = g._driver.execute_query.await_args
    assert call_kwargs.get("name") == "constitution:hospital"


@pytest.mark.asyncio
async def test_get_current_constitution_not_found():
    g = _make_graphiti([])
    result = await get_current_constitution("hospital", g)
    assert result is None


@pytest.mark.asyncio
async def test_get_current_constitution_none_content():
    record = _mock_record("constitution:hospital", None)
    g = _make_graphiti([record])
    result = await get_current_constitution("hospital", g)
    assert result is None


@pytest.mark.asyncio
async def test_get_all_constitutions():
    contents = [
        {"institution": "hospital", "role": "h", "permitted_actions": [], "interaction_protocols": {}, "amendment_tier": "human", "custom": ""},
        {"institution": "job_board", "role": "j", "permitted_actions": [], "interaction_protocols": {}, "amendment_tier": "human", "custom": ""},
    ]
    records = [
        _mock_record("constitution:hospital", json.dumps(contents[0]), "2026-04-30T12:00:00Z"),
        _mock_record("constitution:job_board", json.dumps(contents[1]), "2026-04-30T12:00:00Z"),
    ]
    g = _make_graphiti(records)

    result = await get_all_constitutions(g)
    # Order isn't guaranteed, compare as sets of dicts
    assert len(result) == 2
    # Both contents should be in result
    insts = {r["institution"] for r in result}
    assert "hospital" in insts
    assert "job_board" in insts


@pytest.mark.asyncio
async def test_get_all_constitutions_deduplicates():
    """If an institution has multiple episodes, only the latest is returned."""
    old = {"institution": "hospital", "role": "old", "permitted_actions": [], "interaction_protocols": {}, "amendment_tier": "human", "custom": ""}
    new = {"institution": "hospital", "role": "new", "permitted_actions": [], "interaction_protocols": {}, "amendment_tier": "human", "custom": ""}
    records = [
        _mock_record("constitution:hospital", json.dumps(old), "2025-01-01T00:00:00Z"),
        _mock_record("constitution:hospital", json.dumps(new), "2026-04-30T12:00:00Z"),
    ]
    g = _make_graphiti(records)

    result = await get_all_constitutions(g)
    # Should only return 1 hospital entry (the latest)
    assert len(result) == 1
    assert result[0]["role"] == "new"


@pytest.mark.asyncio
async def test_ingest_constitution_episode():
    g = MagicMock()
    g.add_episode = AsyncMock()
    content = {
        "institution": "hospital",
        "role": "test",
        "permitted_actions": [],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }

    await ingest_constitution_episode("hospital", content, g, paper_id="p-1")

    g.add_episode.assert_awaited_once()
    call_kwargs = g.add_episode.call_args[1]
    assert call_kwargs["name"] == "constitution:hospital"
    assert call_kwargs["group_id"] == "constitution"
    # episode_body should be valid JSON of the content
    assert json.loads(call_kwargs["episode_body"]) == content


@pytest.mark.asyncio
async def test_ingest_constitution_episode_no_paper():
    """Without a paper_id it should still work (seed path)."""
    g = MagicMock()
    g.add_episode = AsyncMock()
    content = {
        "institution": "preamble",
        "role": "Foundation",
        "permitted_actions": [],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }

    await ingest_constitution_episode("preamble", content, g)

    g.add_episode.assert_awaited_once()
    assert g.add_episode.call_args[1]["name"] == "constitution:preamble"
