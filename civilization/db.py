import psycopg_pool
from civilization.config import CIV_POSTGRES_DSN

_pool: psycopg_pool.AsyncConnectionPool | None = None

_SCHEMA_LOCK = 0x72436978

CREATE_AGENTS = """
CREATE TABLE IF NOT EXISTS agents (
    id                 UUID PRIMARY KEY,
    type               TEXT NOT NULL,
    domain             TEXT NOT NULL,
    model              TEXT NOT NULL,
    system_prompt      TEXT NOT NULL,
    graphiti_node_uuid TEXT NOT NULL,
    born_at            TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""

CREATE_LIFECYCLE = """
CREATE TABLE IF NOT EXISTS agent_lifecycle (
    id        BIGSERIAL PRIMARY KEY,
    agent_id  UUID NOT NULL REFERENCES agents(id),
    event     TEXT NOT NULL,
    details   JSONB,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


async def init_pool():
    global _pool
    _pool = psycopg_pool.AsyncConnectionPool(CIV_POSTGRES_DSN, open=False)
    await _pool.open()


async def get_pool() -> psycopg_pool.AsyncConnectionPool:
    if _pool is None:
        await init_pool()
    return _pool


async def init_civ_schema():
    """Idempotent schema creation. Never drops."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
        await conn.execute(CREATE_AGENTS)
        await conn.execute(CREATE_LIFECYCLE)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS agent_lifecycle_agent_idx "
            "ON agent_lifecycle (agent_id)"
        )


async def get_conn():
    """FastAPI dependency yielding one connection (overridable in tests)."""
    pool = await get_pool()
    async with pool.connection() as conn:
        yield conn
