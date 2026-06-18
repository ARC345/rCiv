from civilization.db import CREATE_AGENTS, CREATE_LIFECYCLE


def test_agents_table_has_graphiti_uuid_and_no_status_column():
    assert "graphiti_node_uuid" in CREATE_AGENTS
    # status is derived from agent_lifecycle, never a mutable column
    assert "status" not in CREATE_AGENTS.lower()


def test_lifecycle_table_is_append_only_log():
    assert "agent_lifecycle" in CREATE_LIFECYCLE
    assert "event" in CREATE_LIFECYCLE
    assert "REFERENCES agents(id)" in CREATE_LIFECYCLE
