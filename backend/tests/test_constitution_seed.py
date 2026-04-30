import pytest
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.mark.asyncio
async def test_seed_constitution_calls_ingest_for_all_institutions():
    mock_graphiti = MagicMock()
    mock_ingest = AsyncMock()

    with patch("backend.constitution.seed.get_graphiti", AsyncMock(return_value=mock_graphiti)), \
         patch("backend.constitution.seed.ingest_constitution_episode", mock_ingest):
        from backend.constitution import seed
        await seed.seed_constitution()

    assert mock_ingest.call_count == 4
    institutions = {call.args[0] for call in mock_ingest.call_args_list}
    assert institutions == {"preamble", "hospital", "job_board", "researcher"}


@pytest.mark.asyncio
async def test_seed_constitution_validates_schema():
    mock_graphiti = MagicMock()

    with patch("backend.constitution.seed.get_graphiti", AsyncMock(return_value=mock_graphiti)), \
         patch("backend.constitution.seed.ingest_constitution_episode", AsyncMock()):
        from backend.constitution import seed
        # Should not raise — all 4 data files are valid ConstitutionNode JSON
        await seed.seed_constitution()
