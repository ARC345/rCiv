import pytest
from backend.db.init import init_postgres
from backend.db.postgres import get_conn, get_pool


async def test_papers_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='papers'"
        )
        assert await result.fetchone() is not None


async def test_jobs_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='jobs'"
        )
        assert await result.fetchone() is not None


async def test_api_keys_table_exists():
    await init_postgres()
    async for conn in get_conn():
        result = await conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='api_keys'"
        )
        assert await result.fetchone() is not None


@pytest.mark.asyncio
async def test_claims_table_exists():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'claims'
            ORDER BY column_name
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {
        "id",
        "paper_id",
        "text",
        "claim_type",
        "confidence_score",
        "status",
        "graphiti_node_uuid",
        "created_at",
        "updated_at",
    } <= cols


@pytest.mark.asyncio
async def test_papers_has_claims_extracted_column():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'papers' AND column_name = 'claims_extracted'
        """)
        row = await result.fetchone()
    assert row is not None


@pytest.mark.asyncio
async def test_jobs_has_claim_id_column():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'jobs' AND column_name = 'claim_id'
        """)
        row = await result.fetchone()
    assert row is not None


@pytest.mark.asyncio
async def test_pending_amendments_table_created():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'pending_amendments'
        """)
        cols = {row[0] for row in await result.fetchall()}
    assert {"id", "paper_id", "target_institution", "target_field", "patch", "adoption_tier", "status", "created_at"}.issubset(cols)


@pytest.mark.asyncio
async def test_papers_amendment_patch_column():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'papers' AND column_name = 'amendment_patch'
        """)
        row = await result.fetchone()
    assert row is not None
