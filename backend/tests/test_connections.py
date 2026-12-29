import pytest

from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_conn


async def test_graphiti_connects():
    g = await get_graphiti()
    assert g is not None


async def test_neo4j_ping():
    g = await get_graphiti()
    try:
        await g.driver.client.verify_connectivity()
    except Exception as e:
        pytest.skip(f"Neo4j unavailable: {e}")
    result = await g.driver.execute_query("RETURN 1 AS n")
    assert result is not None


async def test_postgres_ping():
    async for conn in get_conn():
        result = await conn.execute("SELECT 1")
        row = await result.fetchone()
        assert row[0] == 1
