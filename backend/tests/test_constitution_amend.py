import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.constitution.amend import apply_amendment, flag_for_human_review


@pytest.fixture
def hospital_content():
    return {
        "institution": "hospital",
        "role": "Births agents.",
        "permitted_actions": ["birth_agents"],
        "interaction_protocols": {},
        "amendment_tier": "human",
        "custom": "",
    }


@pytest.mark.asyncio
async def test_apply_amendment_institution_not_found():
    mock_graphiti = MagicMock()
    with patch("backend.constitution.amend.get_current_constitution", AsyncMock(return_value=None)):
        with pytest.raises(ValueError, match="not found"):
            await apply_amendment(
                target_institution="nonexistent",
                patch_ops=[],
                paper_id="paper-abc",
                graphiti=mock_graphiti,
            )


@pytest.mark.asyncio
async def test_apply_amendment_patches_content(hospital_content):
    mock_graphiti = MagicMock()
    patch_ops = [{"op": "add", "path": "/permitted_actions/-", "value": "suspend_agents"}]

    with patch("backend.constitution.amend.get_current_constitution", AsyncMock(return_value=hospital_content)), \
         patch("backend.constitution.amend.ingest_constitution_episode", AsyncMock()) as mock_ingest:
        updated = await apply_amendment(
            target_institution="hospital",
            patch_ops=patch_ops,
            paper_id="paper-abc",
            graphiti=mock_graphiti,
        )
    assert "suspend_agents" in updated["permitted_actions"]
    mock_ingest.assert_called_once()


@pytest.mark.asyncio
async def test_flag_for_human_review():
    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock()
    mock_conn.commit = AsyncMock()

    mock_context_manager = AsyncMock()
    mock_context_manager.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_context_manager.__aexit__ = AsyncMock(return_value=None)

    mock_pool = MagicMock()
    mock_pool.connection = MagicMock(return_value=mock_context_manager)

    with patch("backend.constitution.amend.get_pool", AsyncMock(return_value=mock_pool)):
        await flag_for_human_review(
            paper_id="paper-abc",
            target_institution="hospital",
            target_field="permitted_actions",
            patch_ops=[{"op": "add", "path": "/permitted_actions/-", "value": "x"}],
        )

    mock_conn.execute.assert_called_once()
    sql = mock_conn.execute.call_args.args[0]
    assert "pending_amendments" in sql
