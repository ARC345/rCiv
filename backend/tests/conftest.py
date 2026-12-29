import logging

import pytest
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool
from backend.db.init import init_postgres
from backend.auth import Principal, get_principal
from backend.main import app

logger = logging.getLogger(__name__)
_db_error = None


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    global _db_error
    _db_error = None
    try:
        await init_pool()
        await init_postgres()
    except Exception as e:
        _db_error = e
    # Neo4j is optional: most tests replace the graph with a fake. Tests that need
    # the real graph check for it themselves.
    try:
        await init_graphiti()
    except Exception as e:
        logger.warning("Neo4j unavailable for tests: %s", e)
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


@pytest.fixture(autouse=True)
def _run_as_owner(request):
    """Bypass the key check, except in tests with the real_auth marker."""
    if request.node.get_closest_marker("real_auth"):
        yield
        return
    app.dependency_overrides[get_principal] = lambda: Principal("test", "test", "owner")
    yield
    app.dependency_overrides.pop(get_principal, None)
