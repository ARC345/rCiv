from unittest.mock import MagicMock
from backend.db.claims_graph import add_claim_node, add_stance_edge, STANCE_TO_RELATION


def test_stance_to_relation_map():
    assert STANCE_TO_RELATION["supports"] == "SUPPORTS"
    assert STANCE_TO_RELATION["contradicts"] == "CONTRADICTS"
    assert STANCE_TO_RELATION["supersedes"] == "SUPERSEDES"
    # equivalence is a merge, not an edge; QUALIFIES is dropped
    assert "equivalent" not in STANCE_TO_RELATION
    assert "qualifies" not in STANCE_TO_RELATION
    for v in STANCE_TO_RELATION.values():
        assert v == v.upper()


def _mock_graphiti():
    g = MagicMock()
    g.embedder = MagicMock()
    g.driver = MagicMock()
    return g


async def test_add_claim_node_saves_node_with_embedding(monkeypatch):
    g = _mock_graphiti()
    saved = {}

    async def fake_gen(self, embedder):
        saved["embedded"] = True

    async def fake_save(self, driver):
        saved["uuid"] = str(self.uuid)
        saved["labels"] = self.labels
        saved["attrs"] = self.attributes

    monkeypatch.setattr(
        "backend.db.claims_graph.EntityNode.generate_name_embedding", fake_gen
    )
    monkeypatch.setattr("backend.db.claims_graph.EntityNode.save", fake_save)

    uuid = await add_claim_node(
        graphiti=g,
        claim_text="Self-attention scales quadratically",
        claim_type="empirical",
        claim_id="claim-1",
        confidence=0.3,
    )
    assert uuid == saved["uuid"]
    assert saved["embedded"] is True
    assert "Claim" in saved["labels"] and "empirical" in saved["labels"]
    assert saved["attrs"]["claim_id"] == "claim-1"


async def test_add_claim_node_returns_none_on_failure(monkeypatch):
    g = _mock_graphiti()

    async def boom(self, embedder):
        raise RuntimeError("embed down")

    monkeypatch.setattr(
        "backend.db.claims_graph.EntityNode.generate_name_embedding", boom
    )
    uuid = await add_claim_node(
        graphiti=g,
        claim_text="x",
        claim_type="empirical",
        claim_id="c",
        confidence=0.3,
    )
    assert uuid is None


async def test_add_stance_edge_contradicts(monkeypatch):
    g = _mock_graphiti()
    captured = {}

    async def fake_gen(self, embedder):
        captured["embedded"] = True

    async def fake_save(self, driver):
        # Neo4j writes the fact vector unconditionally — embedding MUST precede save
        captured["embedded_before_save"] = captured.get("embedded", False)
        captured["name"] = self.name
        captured["src"] = self.source_node_uuid
        captured["tgt"] = self.target_node_uuid

    monkeypatch.setattr(
        "backend.db.claims_graph.EntityEdge.generate_embedding", fake_gen
    )
    monkeypatch.setattr("backend.db.claims_graph.EntityEdge.save", fake_save)
    ok = await add_stance_edge(g, "uuid-a", "uuid-b", "contradicts")
    assert ok is True
    assert captured["embedded_before_save"] is True
    assert captured["name"] == "CONTRADICTS"
    assert captured["src"] == "uuid-a" and captured["tgt"] == "uuid-b"


async def test_add_stance_edge_fact_uses_claim_texts(monkeypatch):
    g = _mock_graphiti()
    captured = {}

    async def fake_gen(self, embedder):
        pass

    async def fake_save(self, driver):
        captured["fact"] = self.fact

    monkeypatch.setattr(
        "backend.db.claims_graph.EntityEdge.generate_embedding", fake_gen
    )
    monkeypatch.setattr("backend.db.claims_graph.EntityEdge.save", fake_save)
    ok = await add_stance_edge(
        g,
        "uuid-a",
        "uuid-b",
        "supports",
        fact='"Claim A text" supports "Claim B text"',
    )
    assert ok is True
    assert captured["fact"] == '"Claim A text" supports "Claim B text"'


async def test_add_stance_edge_unknown_stance_returns_false(monkeypatch):
    g = _mock_graphiti()
    called = {"saved": False}

    async def fake_save(self, driver):
        called["saved"] = True

    monkeypatch.setattr("backend.db.claims_graph.EntityEdge.save", fake_save)
    # equivalence is a merge, not an edge — must not produce an edge
    ok = await add_stance_edge(g, "uuid-a", "uuid-b", "equivalent")
    assert ok is False
    assert called["saved"] is False


async def test_add_stance_edge_returns_false_on_save_error(monkeypatch):
    g = _mock_graphiti()

    async def boom(self, driver):
        raise RuntimeError("neo4j down")

    monkeypatch.setattr("backend.db.claims_graph.EntityEdge.save", boom)
    ok = await add_stance_edge(g, "uuid-a", "uuid-b", "supports")
    assert ok is False
