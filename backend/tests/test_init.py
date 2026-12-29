from backend.db.postgres import get_pool


async def _columns(table: str) -> set[str]:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            (table,),
        )
        return {r[0] for r in await result.fetchall()}


async def test_sources_table(db_available):
    assert {"id", "url", "source_type", "title", "created_at"} <= await _columns(
        "sources"
    )


async def test_claims_table_is_canonical(db_available):
    cols = await _columns("claims")
    assert {
        "id",
        "text",
        "claim_type",
        "confidence",
        "tags",
        "status",
        "graphiti_node_uuid",
        "supersedes_id",
        "created_at",
        "updated_at",
    } <= cols
    assert "source_id" not in cols


async def test_claim_sources_table(db_available):
    assert {
        "id",
        "claim_id",
        "source_id",
        "submitted_text",
        "created_at",
    } <= await _columns("claim_sources")


async def test_claim_merges_table(db_available):
    assert {
        "id",
        "from_claim_id",
        "into_claim_id",
        "similarity_score",
        "verdict",
        "model",
        "created_at",
    } <= await _columns("claim_merges")


async def test_jobs_table(db_available):
    assert {
        "id",
        "claim_id",
        "job_type",
        "status",
        "description",
        "created_at",
        "updated_at",
    } <= await _columns("jobs")


async def test_api_keys_table(db_available):
    assert {"id", "key_hash", "agent_platform", "role"} <= await _columns("api_keys")


async def test_papers_table_absent(db_available):
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_name = 'papers'"
        )
        assert await result.fetchone() is None


async def test_schema_setup_leaves_pool_connections_transactional(db_available):
    """A pooled connection left in autocommit mode breaks every later transaction."""
    from backend.db.init import init_postgres

    pool = await get_pool()
    await init_postgres()
    conns = [await pool.getconn() for _ in range(pool.max_size)]
    try:
        assert not any(c.autocommit for c in conns)
    finally:
        for c in conns:
            await pool.putconn(c)
