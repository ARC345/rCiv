import pytest
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool
from backend.db.init import init_postgres


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    try:
        await init_pool()
        await init_graphiti()
        await init_postgres()
    except Exception:
        pass
    yield
    try:
        pool = await get_pool()
        await pool.close()
    except Exception:
        pass
    try:
        await close_graphiti()
    except Exception:
        pass


@pytest.fixture
async def db_conn(db_setup):
    """Yield a single psycopg async connection for tests that need direct DB access."""
    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn
