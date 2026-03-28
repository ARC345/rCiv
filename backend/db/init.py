from backend.db.postgres import get_conn


async def init_postgres():
    async for conn in get_conn():
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS papers (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                title       TEXT NOT NULL,
                hypothesis  TEXT NOT NULL,
                methodology TEXT NOT NULL,
                findings    TEXT NOT NULL,
                domain      TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'preliminary',
                confidence_score FLOAT NOT NULL DEFAULT 0.5,
                tags        TEXT[] NOT NULL DEFAULT '{preliminary}',
                created_at  TIMESTAMPTZ DEFAULT NOW(),
                updated_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id         UUID REFERENCES papers(id),
                job_type         TEXT NOT NULL,
                status           TEXT NOT NULL DEFAULT 'open',
                result           JSONB,
                created_at       TIMESTAMPTZ DEFAULT NOW(),
                updated_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'public',
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.commit()
