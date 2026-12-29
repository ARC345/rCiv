import httpx
import pytest

from civilization.db import get_pool, init_civ_schema
from civilization.platform_client import PlatformClient
from civilization.hospital.service import birth_agent, retire_agent

pytestmark = pytest.mark.integration


async def _platform_up() -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            return (await c.get("http://localhost:8000/health")).status_code == 200
    except httpx.HTTPError:
        return False


async def test_birth_then_retire_end_to_end():
    if not await _platform_up():
        pytest.skip("platform dev server not running on :8000")
    try:
        await init_civ_schema()
    except Exception as e:
        pytest.skip(f"rciv_civ unavailable: {e}")

    client = PlatformClient()
    pool = await get_pool()
    async with pool.connection() as conn:
        agent_id = await birth_agent("researcher", "cs.AI", None, client, conn=conn)

        result = await conn.execute(
            "SELECT type, domain, graphiti_node_uuid FROM agents WHERE id = %s",
            (agent_id,),
        )
        row = await result.fetchone()
        assert row[0] == "researcher" and row[1] == "cs.AI" and row[2]

        ev = await conn.execute(
            "SELECT event FROM agent_lifecycle WHERE agent_id = %s ORDER BY id",
            (agent_id,),
        )
        assert [r[0] for r in await ev.fetchall()] == ["born"]

        await retire_agent(agent_id, "wrapping up", client, conn=conn)
        ev2 = await conn.execute(
            "SELECT event FROM agent_lifecycle WHERE agent_id = %s ORDER BY id",
            (agent_id,),
        )
        assert [r[0] for r in await ev2.fetchall()] == ["born", "retired"]
    await client.aclose()
