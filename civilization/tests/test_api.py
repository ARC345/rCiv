import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    # Make the API testable offline: stub the service (so no real PlatformClient call)
    # and override get_conn (so no real rciv_civ connection). The constitution endpoint
    # loads real YAML and needs neither.
    import civilization.api.hospital as h

    async def fake_birth(type, domain, model, client, *, conn):
        if type == "researcher":
            return "agent-uuid-1"
        raise ValueError("bad type")

    monkeypatch.setattr(h, "birth_agent", fake_birth)

    async def fake_retire(agent_id, legacy_summary, client, *, conn):
        if agent_id == "missing":
            raise ValueError("agent 'missing' not found")
        if agent_id == "graph-down":
            raise RuntimeError("platform 502")
        return None

    monkeypatch.setattr(h, "retire_agent", fake_retire)

    from civilization.api.app import app
    from civilization.db import get_conn

    async def fake_conn():
        yield object()  # never used — fake_birth ignores conn

    app.dependency_overrides[get_conn] = fake_conn

    yield TestClient(app)
    app.dependency_overrides.clear()


def test_get_constitution_returns_agent_types(client):
    r = client.get("/constitution")
    assert r.status_code == 200
    assert "researcher" in r.json()["agent_types"]


def test_birth_returns_agent_id(client):
    r = client.post("/hospital/birth", json={"type": "researcher", "domain": "cs.AI"})
    assert r.status_code == 201
    assert r.json()["agent_id"] == "agent-uuid-1"


def test_birth_unknown_type_422(client):
    r = client.post("/hospital/birth", json={"type": "wizard", "domain": "cs.AI"})
    assert r.status_code == 422


def test_retire_returns_agent_id(client):
    r = client.post("/hospital/retire/agent-uuid-1", json={"legacy_summary": "done"})
    assert r.status_code == 200
    assert r.json()["agent_id"] == "agent-uuid-1"


def test_retire_unknown_agent_404(client):
    r = client.post("/hospital/retire/missing", json={})
    assert r.status_code == 404


def test_retire_graph_failure_502(client):
    r = client.post("/hospital/retire/graph-down", json={})
    assert r.status_code == 502
