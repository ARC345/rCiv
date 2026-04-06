from backend.db.postgres import get_pool


async def init_postgres():
    pool = await get_pool()
    async with await pool.connection() as conn:
        await conn.set_autocommit(True)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS papers (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                title            TEXT NOT NULL,
                hypothesis       TEXT NOT NULL,
                methodology      TEXT NOT NULL,
                findings         TEXT NOT NULL,
                domain           TEXT NOT NULL,
                status           TEXT NOT NULL DEFAULT 'preliminary'
                                     CHECK (status IN ('preliminary', 'verified', 'disputed', 'retracted')),
                confidence_score FLOAT NOT NULL DEFAULT 0.5,
                tags             TEXT[] NOT NULL DEFAULT '{preliminary}',
                graphiti_synced  BOOLEAN NOT NULL DEFAULT FALSE,
                created_at       TIMESTAMPTZ DEFAULT NOW(),
                updated_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id   UUID REFERENCES papers(id) ON DELETE CASCADE,
                job_type   TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending', 'running', 'completed', 'failed')),
                result     JSONB,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'public'
                                   CHECK (role IN ('public', 'civilization')),
                expires_at     TIMESTAMPTZ,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)
