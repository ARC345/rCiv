from backend.db.postgres import get_pool

_SCHEMA_LOCK = 0x72436977

_TABLES_FK_SAFE_DROP_ORDER = [
    "jobs",
    "claim_merges",
    "claim_sources",
    "claims",
    "paper_revisions",
    "papers",  # legacy
]


async def init_postgres():
    """Idempotent schema creation in one transaction. Never drops — safe to run on every
    startup. The lock serializes processes that start at the same time."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS sources (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                url         TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL CHECK (source_type IN ('arxiv','doi','url','agent')),
                title       TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                text               TEXT NOT NULL,
                claim_type         TEXT NOT NULL CHECK (claim_type IN
                                       ('empirical','methodological','conceptual','boundary')),
                confidence         FLOAT NOT NULL DEFAULT 0.4,
                tags               TEXT[] NOT NULL DEFAULT '{preliminary}',
                status             TEXT NOT NULL DEFAULT 'pending'
                                       CHECK (status IN ('pending','resolved','merged')),
                graphiti_node_uuid TEXT,
                supersedes_id      UUID REFERENCES claims(id),
                created_at         TIMESTAMPTZ DEFAULT NOW(),
                updated_at         TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS claims_status_idx ON claims (status)"
        )

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claim_sources (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                claim_id       UUID NOT NULL REFERENCES claims(id),
                source_id      UUID NOT NULL REFERENCES sources(id),
                submitted_text TEXT NOT NULL,
                created_at     TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (claim_id, source_id)
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS claim_sources_claim_id_idx ON claim_sources (claim_id)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS claim_sources_source_id_idx ON claim_sources (source_id)"
        )

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claim_merges (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                from_claim_id    UUID NOT NULL REFERENCES claims(id),
                into_claim_id    UUID NOT NULL REFERENCES claims(id),
                similarity_score FLOAT,
                verdict          TEXT,
                model            TEXT,
                created_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS claim_merges_into_idx ON claim_merges (into_claim_id)"
        )

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                claim_id    UUID NOT NULL REFERENCES claims(id),
                job_type    TEXT NOT NULL CHECK (job_type IN ('resolve')),
                status      TEXT NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending','running','completed','failed')),
                description TEXT,
                created_at  TIMESTAMPTZ DEFAULT NOW(),
                updated_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS jobs_claim_id_idx ON jobs (claim_id)"
        )
        await conn.execute("""
            ALTER TABLE jobs
                ADD COLUMN IF NOT EXISTS attempts   INT NOT NULL DEFAULT 0,
                ADD COLUMN IF NOT EXISTS last_error TEXT,
                ADD COLUMN IF NOT EXISTS run_after  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS jobs_active_idx ON jobs (status, created_at) "
            "WHERE status IN ('pending','running')"
        )

        # The secret is stored as plain text, because each delivery signs with it.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS webhooks (
                id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                event_type TEXT NOT NULL,
                url        TEXT NOT NULL,
                secret     TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (event_type, url)
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                key_hash       TEXT UNIQUE NOT NULL,
                agent_platform TEXT NOT NULL,
                role           TEXT NOT NULL DEFAULT 'viewer'
                                   CHECK (role IN ('viewer','contributor','admin','owner')),
                expires_at     TIMESTAMPTZ,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)


async def reset_postgres():
    """Destructive hard-cut. Drops legacy + claim tables in FK-safe order. NOT run on boot."""
    pool = await get_pool()
    async with pool.connection() as conn:
        for table in _TABLES_FK_SAFE_DROP_ORDER:
            await conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
