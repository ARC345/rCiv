"""Drop + recreate rciv_civ tables. Run: pixi run python scripts/civ_db_reset.py"""
import asyncio
from civilization.db import get_pool, init_civ_schema


async def main():
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.set_autocommit(True)
        await conn.execute("DROP TABLE IF EXISTS agent_lifecycle")
        await conn.execute("DROP TABLE IF EXISTS agents")
    await init_civ_schema()
    print("✓ rciv_civ reset")


if __name__ == "__main__":
    asyncio.run(main())
