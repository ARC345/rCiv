import pytest
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool


@pytest.fixture(scope="session", autouse=True)
async def db_setup():
    await init_pool()
    await init_graphiti()
    yield
    pool = await get_pool()
    await pool.close()
    await close_graphiti()
