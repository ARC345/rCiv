import pytest
from civilization.hospital import service


class FakeClient:
    def __init__(self):
        self.retired = []

    async def write_agent_identity(self, *a, **k):
        return "node-1"

    async def retire_agent_identity(self, node_uuid, legacy_summary=None):
        self.retired.append((node_uuid, legacy_summary))


class FakeConn:
    def __init__(self):
        self.calls = []
        self.committed = False

    async def execute(self, sql, params=None):
        self.calls.append((sql, params))

    async def commit(self):
        self.committed = True


class FakeRow:
    def __init__(self, node_uuid):
        self._u = node_uuid

    async def fetchone(self):
        return (self._u,)


async def test_birth_unknown_type_raises(monkeypatch):
    with pytest.raises(ValueError):
        await service.birth_agent(
            "nonsense", "cs.AI", None, FakeClient(), conn=FakeConn()
        )


async def test_birth_inserts_row_and_lifecycle_then_commits(monkeypatch):
    conn = FakeConn()
    agent_id = await service.birth_agent(
        "researcher", "cs.AI", None, FakeClient(), conn=conn
    )
    assert agent_id
    sqls = " ".join(c[0] for c in conn.calls)
    assert "INSERT INTO agents" in sqls
    assert "INSERT INTO agent_lifecycle" in sqls
    assert conn.committed is True


async def test_birth_does_not_persist_when_graph_write_raises(monkeypatch):
    class Boom(FakeClient):
        async def write_agent_identity(self, *a, **k):
            raise RuntimeError("graph down")

    conn = FakeConn()
    with pytest.raises(RuntimeError):
        await service.birth_agent("researcher", "cs.AI", None, Boom(), conn=conn)
    assert conn.calls == []  # nothing written
    assert conn.committed is False


async def test_retire_calls_graph_then_appends_event(monkeypatch):
    conn = FakeConn()
    conn.execute = _capture_select_then_record(conn, FakeRow("node-1"))
    client = FakeClient()
    await service.retire_agent("agent-1", "did well", client, conn=conn)
    assert client.retired == [("node-1", "did well")]
    assert conn.committed is True


def _capture_select_then_record(conn, row):
    async def execute(sql, params=None):
        conn.calls.append((sql, params))
        if sql.strip().upper().startswith("SELECT"):
            return row

    return execute
