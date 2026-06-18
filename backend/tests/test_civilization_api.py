from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from backend.main import app


@pytest.fixture
def client(monkeypatch):
    # TestClient(app) without `with` does NOT run lifespan, so graphiti is never
    # initialized. The endpoints call `await get_graphiti()` directly — stub it so
    # the tests never dial Neo4j offline. add_agent_node / add_retirement_edge are
    # stubbed per-test (they ignore the graphiti arg).
    async def fake_get_graphiti():
        return MagicMock()

    monkeypatch.setattr("backend.api.civilization.get_graphiti", fake_get_graphiti)
    return TestClient(app)


def test_write_agent_identity_returns_node_uuid(client, monkeypatch):
    async def fake_add(graphiti, agent_id, type, domain, model):
        return "node-xyz"

    monkeypatch.setattr("backend.api.civilization.add_agent_node", fake_add)

    r = client.post(
        "/civilization/agents",
        json={
            "agent_id": "a1",
            "type": "researcher",
            "domain": "cs.AI",
            "model": "m",
        },
    )
    assert r.status_code == 201
    assert r.json()["node_uuid"] == "node-xyz"


def test_write_agent_identity_502_on_graph_failure(client, monkeypatch):
    async def fake_add(*a, **k):
        return None

    monkeypatch.setattr("backend.api.civilization.add_agent_node", fake_add)

    r = client.post(
        "/civilization/agents",
        json={
            "agent_id": "a1",
            "type": "researcher",
            "domain": "cs.AI",
            "model": "m",
        },
    )
    assert r.status_code == 502


def test_retire_agent_identity_writes_edge(client, monkeypatch):
    async def fake_edge(graphiti, node_uuid, legacy_summary):
        assert node_uuid == "node-xyz"
        return True

    monkeypatch.setattr("backend.api.civilization.add_retirement_edge", fake_edge)

    r = client.post(
        "/civilization/agents/node-xyz/retire", json={"legacy_summary": "ok"}
    )
    assert r.status_code == 200
