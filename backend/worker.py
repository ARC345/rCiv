"""Background worker: polls jobs, dispatches with bounded concurrency.
SELECT FOR UPDATE SKIP LOCKED so multiple workers coexist safely."""

import asyncio
import logging

from backend.config import settings
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
_worker_task: asyncio.Task | None = None


async def enqueue_resolve(claim_id: str, description: str = "") -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO jobs (claim_id, job_type, description) VALUES (%s, 'resolve', %s)",
            (claim_id, description),
        )
        await conn.commit()


async def _claim_job():
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                """
            UPDATE jobs SET status='running', updated_at=NOW()
            WHERE id = (SELECT id FROM jobs WHERE status='pending'
                        ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, claim_id, job_type
            """
            )
        ).fetchone()
        await conn.commit()
    return (str(row[0]), str(row[1]), row[2]) if row else None


async def _mark_job(job_id: str, status: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET status=%s, updated_at=NOW() WHERE id=%s", (status, job_id)
        )
        await conn.commit()


async def _worker_loop(semaphore: asyncio.Semaphore) -> None:
    while True:
        try:
            claimed = await _claim_job()
            if not claimed:
                await asyncio.sleep(settings.worker_poll_interval)
                continue
            job_id, claim_id, job_type = claimed
            async with semaphore:
                try:
                    if job_type == "resolve":
                        from backend.resolve import run_resolve

                        await run_resolve(claim_id)
                    await _mark_job(job_id, "completed")
                except Exception as e:
                    logger.error("job %s failed: %s", job_id, e)
                    await _mark_job(job_id, "failed")
                await asyncio.sleep(settings.resolve_job_delay)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("worker loop error: %s", e)
            await asyncio.sleep(settings.worker_poll_interval)


async def start_worker() -> None:
    global _worker_task
    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    _worker_task = asyncio.create_task(_worker_loop(semaphore))
    logger.info("worker started (concurrency=%d)", settings.worker_concurrency)


async def stop_worker() -> None:
    global _worker_task
    if _worker_task:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
