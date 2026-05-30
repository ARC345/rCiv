import pytest
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool
from backend.db.init import init_postgres

_db_error = None


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    global _db_error
    _db_error = None
    try:
        await init_pool()
        await init_graphiti()
        await init_postgres()
    except Exception as e:
        _db_error = e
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
    if _db_error:
        pytest.skip(f"DB unavailable: {_db_error}")
    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn


@pytest.fixture
async def db_available(db_setup):
    """Skip the test cleanly when PostgreSQL is unavailable."""
    if _db_error:
        pytest.skip(f"DB unavailable: {_db_error}")
