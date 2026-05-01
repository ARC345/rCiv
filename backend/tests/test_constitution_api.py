import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
from backend.main import app

HOSPITAL = {
    "institution": "hospital",
    "role": "Births agents.",
    "permitted_actions": ["birth_agents"],
    "interaction_protocols": {},
    "amendment_tier": "human",
    "custom": "",
}


@pytest.mark.asyncio
async def test_get_constitution_institution_not_found():
    # store stub returns None → 404
    with patch("backend.api.constitution.get_graphiti", AsyncMock(return_value=MagicMock())), \
         patch("backend.api.constitution.get_current_constitution", AsyncMock(return_value=None)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/hospital")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_get_constitution_institution_found():
    with patch("backend.api.constitution.get_graphiti", AsyncMock(return_value=MagicMock())), \
         patch("backend.api.constitution.get_current_constitution", AsyncMock(return_value=HOSPITAL)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/hospital")
    assert r.status_code == 200
    assert r.json()["institution"] == "hospital"


@pytest.mark.asyncio
async def test_list_all_constitutions_empty_stub():
    # store stub returns [] — API returns empty list
    with patch("backend.api.constitution.get_graphiti", AsyncMock(return_value=MagicMock())), \
         patch("backend.api.constitution.get_all_constitutions", AsyncMock(return_value=[])):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution")
    assert r.status_code == 200
    assert r.json() == []


@pytest.mark.asyncio
async def test_list_pending_amendments_empty():
    with patch("backend.api.constitution._fetch_pending_amendments", AsyncMock(return_value=[])):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/constitution/amendments/pending")
    assert r.status_code == 200
    assert r.json() == []


@pytest.mark.asyncio
async def test_approve_amendment_not_found():
    with patch("backend.api.constitution._fetch_amendment_by_id", AsyncMock(return_value=None)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/constitution/amendments/nonexistent-id/approve")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_approve_amendment_success():
    amendment = {
        "id": "uuid-1",
        "paper_id": "paper-1",
        "target_institution": "hospital",
        "target_field": "permitted_actions",
        "patch": [{"op": "add", "path": "/permitted_actions/-", "value": "x"}],
    }
    with patch("backend.api.constitution._fetch_amendment_by_id", AsyncMock(return_value=amendment)), \
         patch("backend.api.constitution._mark_amendment_approved", AsyncMock()), \
         patch("backend.api.constitution.get_graphiti", AsyncMock(return_value=MagicMock())), \
         patch("backend.api.constitution.apply_amendment", AsyncMock(return_value=HOSPITAL)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/constitution/amendments/uuid-1/approve")
    assert r.status_code == 200
    assert r.json()["status"] == "applied"
