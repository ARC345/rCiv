import psycopg_pool
from backend.config import settings

_pool: psycopg_pool.AsyncConnectionPool | None = None


async def init_pool():
    global _pool
    _pool = psycopg_pool.AsyncConnectionPool(settings.postgres_dsn, open=False)
    await _pool.open()


async def get_pool() -> psycopg_pool.AsyncConnectionPool:
    if _pool is None:
        await init_pool()
    return _pool


async def get_conn():
    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn
