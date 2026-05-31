import logging
import pytest

logger = logging.getLogger(__name__)

_db_error = None


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    """Initialize DB connections lazily. Skipped gracefully if dependencies are missing."""
    global _db_error
    _db_error = None
    try:
        from backend.db.graphiti_client import init_graphiti, close_graphiti
        from backend.db.postgres import init_pool, get_pool
        from backend.db.init import init_postgres

        await init_pool()
        await init_graphiti()
        await init_postgres()
    except ImportError as e:
        _db_error = f"Dependency missing: {e}"
        logger.warning("DB dependencies unavailable — DB-dependent tests will skip: %s", _db_error)
    except Exception as e:
        _db_error = str(e)
        logger.warning("DB unavailable — DB-dependent tests will skip: %s", _db_error)
    yield
    if _db_error:
        return
    try:
        from backend.db.postgres import get_pool

        pool = await get_pool()
        await pool.close()
    except Exception:
        pass
    try:
        from backend.db.graphiti_client import close_graphiti

        await close_graphiti()
    except Exception:
        pass


@pytest.fixture
async def db_conn(db_setup):
    """Yield a single psycopg async connection for tests that need direct DB access."""
    if _db_error:
        pytest.skip(f"DB unavailable: {_db_error}")
    from backend.db.postgres import get_pool

    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn
