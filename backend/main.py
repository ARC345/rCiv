import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Response

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

from backend.db.graphiti_client import (  # noqa: E402
    close_graphiti,
    get_graphiti,
    init_graphiti,
)
from backend.db.postgres import init_pool, get_pool  # noqa: E402
from backend.db.init import init_postgres  # noqa: E402
from backend.events import stop_deliveries  # noqa: E402
from backend.worker import start_worker, stop_worker, worker_alive  # noqa: E402
from backend.api.claims import router as claims_router  # noqa: E402
from backend.api.webhooks import router as webhooks_router  # noqa: E402
from backend.api.sources import router as sources_router  # noqa: E402
from backend.api.query import router as query_router  # noqa: E402
from backend.api.stats import router as stats_router  # noqa: E402
from backend.api.civilization import router as civilization_router  # noqa: E402
from backend.api.auth import router as auth_router  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_graphiti()
    await init_postgres()
    await start_worker()
    yield
    await stop_worker()
    await stop_deliveries()
    pool = await get_pool()
    await pool.close()
    await close_graphiti()


app = FastAPI(title="RAS Research Platform", lifespan=lifespan)
app.include_router(claims_router)
app.include_router(webhooks_router)
app.include_router(sources_router)
app.include_router(query_router)
app.include_router(stats_router)
app.include_router(civilization_router)
app.include_router(auth_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


async def _check_postgres() -> bool:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
    return True


async def _check_neo4j() -> bool:
    await (await get_graphiti()).driver.client.verify_connectivity()
    return True


async def _check_worker() -> bool:
    return worker_alive()


@app.get("/ready")
async def ready(response: Response):
    """200 only if the databases answer and the job worker runs. /health is liveness."""

    async def run(check) -> bool:
        try:
            return await asyncio.wait_for(check(), 5)
        except Exception as e:
            logging.getLogger(__name__).warning("%s: %r", check.__name__, e)
            return False

    checks = {
        "postgres": _check_postgres,
        "neo4j": _check_neo4j,
        "worker": _check_worker,
    }
    results = await asyncio.gather(*(run(c) for c in checks.values()))
    if not all(results):
        response.status_code = 503
    return dict(zip(checks, results))
