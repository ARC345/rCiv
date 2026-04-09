import pytest
from backend.tests.conftest import *  # noqa: F401,F403

_TEST_ARXIV_IDS = ["test.00001", "test.00002", "test.00003"]


@pytest.fixture(autouse=True)
async def cleanup_test_papers(db_conn):
    """Remove seed-script test rows before each test so insert_paper tests are idempotent."""
    for arxiv_id in _TEST_ARXIV_IDS:
        await db_conn.execute(
            "DELETE FROM papers WHERE metadata->>'arxiv_id' = %s",
            (arxiv_id,),
        )
    await db_conn.commit()
    yield
