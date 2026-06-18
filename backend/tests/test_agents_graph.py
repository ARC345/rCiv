from unittest.mock import MagicMock
from backend.db.agents_graph import add_agent_node, add_retirement_edge, AGENT_GROUP_ID


def _mock_graphiti():
    g = MagicMock()
    g.embedder = MagicMock()
    g.driver = MagicMock()
    return g


async def test_add_agent_node_saves_with_labels_and_attrs(monkeypatch):
    g = _mock_graphiti()
    saved = {}

    async def fake_gen(self, embedder):
        saved["embedded"] = True

    async def fake_save(self, driver):
        saved["uuid"] = str(self.uuid)
        saved["labels"] = self.labels
        saved["attrs"] = self.attributes
        saved["group"] = self.group_id

    monkeypatch.setattr(
        "backend.db.agents_graph.EntityNode.generate_name_embedding", fake_gen
    )
    monkeypatch.setattr("backend.db.agents_graph.EntityNode.save", fake_save)

    uuid = await add_agent_node(
        g, "agent-1", "researcher", "cs.AI", "groq/llama-3.3-70b-versatile"
    )
    assert uuid == saved["uuid"]
    assert saved["embedded"] is True
    assert "Agent" in saved["labels"] and "researcher" in saved["labels"]
    assert saved["attrs"]["agent_id"] == "agent-1"
    assert saved["attrs"]["status"] == "active"
    assert saved["group"] == AGENT_GROUP_ID


async def test_add_agent_node_returns_none_on_failure(monkeypatch):
    g = _mock_graphiti()

    async def boom(self, embedder):
        raise RuntimeError("embed down")

    monkeypatch.setattr(
        "backend.db.agents_graph.EntityNode.generate_name_embedding", boom
    )
    assert await add_agent_node(g, "a", "researcher", "cs.AI", "m") is None


async def test_add_retirement_edge_saves_self_edge(monkeypatch):
    g = _mock_graphiti()
    saved = {}

    async def fake_gen(self, embedder):
        saved["embedded"] = True

    async def fake_save(self, driver):
        saved["name"] = self.name
        saved["src"] = self.source_node_uuid
        saved["dst"] = self.target_node_uuid
        saved["attrs"] = self.attributes

    monkeypatch.setattr(
        "backend.db.agents_graph.EntityEdge.generate_embedding", fake_gen
    )
    monkeypatch.setattr("backend.db.agents_graph.EntityEdge.save", fake_save)

    ok = await add_retirement_edge(g, "node-uuid-1", "did good work")
    assert ok is True
    assert saved["name"] == "RETIRED"
    assert saved["src"] == saved["dst"] == "node-uuid-1"
    assert saved["attrs"]["legacy_summary"] == "did good work"
