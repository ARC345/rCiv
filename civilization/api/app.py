import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI

logging.basicConfig(level=logging.INFO)

from civilization.db import init_pool, get_pool, init_civ_schema  # noqa: E402
from civilization.api.hospital import router as hospital_router  # noqa: E402
from civilization.api.constitution import router as constitution_router  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    await init_civ_schema()
    yield
    pool = await get_pool()
    await pool.close()


app = FastAPI(title="RAS Civilization — Hospital", lifespan=lifespan)
app.include_router(hospital_router)
app.include_router(constitution_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
