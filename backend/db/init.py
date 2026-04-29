from backend.db.postgres import get_pool


async def init_postgres():
    pool = await get_pool()
    async with pool.connection() as conn:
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
                tags             TEXT[] NOT NULL DEFAULT '{}',
                arxiv_id         TEXT,
                graphiti_synced  BOOLEAN NOT NULL DEFAULT FALSE,
                created_at       TIMESTAMPTZ DEFAULT NOW(),
                updated_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS paper_revisions (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id         UUID REFERENCES papers(id) ON DELETE CASCADE,
                revision_number  INT NOT NULL,
                title            TEXT NOT NULL,
                hypothesis       TEXT NOT NULL,
                methodology      TEXT NOT NULL,
                findings         TEXT NOT NULL,
                domain           TEXT NOT NULL,
                confidence_score FLOAT NOT NULL,
                status           TEXT NOT NULL,
                tags             TEXT[] NOT NULL DEFAULT '{}',
                patch_note       TEXT,
                revised_at       TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS paper_revisions_paper_id_idx
            ON paper_revisions (paper_id, revision_number DESC)
        """)
        # Migrations: metadata → tags + arxiv_id
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS tags TEXT[] NOT NULL DEFAULT '{}'
        """)
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS arxiv_id TEXT
        """)
        await conn.execute("""
            ALTER TABLE papers DROP COLUMN IF EXISTS metadata
        """)
        await conn.execute("""
            ALTER TABLE paper_revisions
                ADD COLUMN IF NOT EXISTS tags TEXT[] NOT NULL DEFAULT '{}'
        """)
        await conn.execute("""
            ALTER TABLE paper_revisions DROP COLUMN IF EXISTS metadata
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
                role           TEXT NOT NULL DEFAULT 'viewer'
                                   CHECK (role IN ('viewer', 'contributor', 'admin', 'owner')),
                expires_at     TIMESTAMPTZ,
                created_at     TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id          UUID REFERENCES papers(id) ON DELETE CASCADE,
                text              TEXT NOT NULL,
                claim_type        TEXT NOT NULL CHECK (claim_type IN
                                      ('empirical', 'methodological', 'conceptual', 'boundary')),
                confidence_score  FLOAT NOT NULL CHECK (confidence_score BETWEEN 0.0 AND 1.0),
                status            TEXT NOT NULL DEFAULT 'preliminary'
                                      CHECK (status IN
                                          ('preliminary', 'verified', 'disputed', 'retracted')),
                graphiti_node_uuid TEXT,
                created_at        TIMESTAMPTZ DEFAULT NOW(),
                updated_at        TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE (paper_id, text)
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS claims_paper_id_idx ON claims (paper_id)
        """)
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS claims_extracted BOOLEAN NOT NULL DEFAULT FALSE
        """)
        await conn.execute("""
            ALTER TABLE jobs
                ADD COLUMN IF NOT EXISTS claim_id UUID REFERENCES claims(id) ON DELETE CASCADE
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS jobs_claim_id_idx ON jobs (claim_id)
        """)
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS body TEXT
        """)
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS amendment_patch JSONB
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_amendments (
                id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id           UUID REFERENCES papers(id) ON DELETE CASCADE,
                target_institution TEXT NOT NULL,
                target_field       TEXT,
                patch              JSONB NOT NULL,
                adoption_tier      TEXT NOT NULL DEFAULT 'human'
                                       CHECK (adoption_tier IN ('auto', 'human')),
                status             TEXT NOT NULL DEFAULT 'pending'
                                       CHECK (status IN ('pending', 'approved', 'rejected')),
                created_at         TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS pending_amendments_status_idx
            ON pending_amendments (status)
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS pending_amendments_paper_id_idx
            ON pending_amendments (paper_id)
        """)
