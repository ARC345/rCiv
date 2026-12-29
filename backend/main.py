import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

from backend.db.graphiti_client import init_graphiti, close_graphiti  # noqa: E402
from backend.db.postgres import init_pool, get_pool  # noqa: E402
from backend.db.init import init_postgres  # noqa: E402
from backend.events import stop_deliveries  # noqa: E402
from backend.worker import start_worker, stop_worker  # noqa: E402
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
