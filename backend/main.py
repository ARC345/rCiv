from contextlib import asynccontextmanager
from fastapi import FastAPI
from backend.db.graphiti_client import init_graphiti, close_graphiti
from backend.db.postgres import init_pool, get_pool
from backend.db.init import init_postgres
from backend.worker import start_worker, stop_worker
from backend.api.papers import router as papers_router
from backend.api.query import router as query_router
from backend.api.webhooks import router as webhooks_router
from backend.api.claims import router as claims_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_graphiti()
    await init_postgres()
    await start_worker()
    yield
    await stop_worker()
    pool = await get_pool()
    await pool.close()
    await close_graphiti()


app = FastAPI(title="RAS Research Platform", lifespan=lifespan)

app.include_router(papers_router)
app.include_router(query_router)
app.include_router(webhooks_router)
app.include_router(claims_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
