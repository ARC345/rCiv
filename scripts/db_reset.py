"""One-shot hard cut: drop legacy/claim tables, recreate the canonical schema.
Run deliberately: `pixi run db-reset`. Never runs on app startup."""
import asyncio
from backend.db.postgres import init_pool, get_pool
from backend.db.init import reset_postgres, init_postgres


async def main():
    await init_pool()
    await reset_postgres()
    await init_postgres()
    pool = await get_pool()
    await pool.close()
    print("✓ database reset to canonical-claims schema")


if __name__ == "__main__":
    asyncio.run(main())
