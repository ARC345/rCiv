import pytest
from backend.db.init import init_postgres
from backend.db.postgres import get_conn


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
