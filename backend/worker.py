"""
Verification worker.

Polls the jobs table for pending verification tasks and runs them with
bounded concurrency. Uses SELECT FOR UPDATE SKIP LOCKED so multiple
workers (or a future multi-process setup) can coexist safely.
"""
import asyncio
import logging

from backend.config import settings
from backend.db.postgres import get_pool
from backend.verification import run_verification

logger = logging.getLogger(__name__)

_worker_task: asyncio.Task | None = None


async def enqueue(paper_id: str) -> None:
    """Insert a pending verification job for paper_id."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO jobs (paper_id, job_type, status) VALUES (%s, 'verification', 'pending')",
            (paper_id,),
        )
        await conn.commit()


async def _claim_job() -> str | None:
    """
    Atomically claim one pending job and mark it running.
    Returns the paper_id, or None if the queue is empty.
    """
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            UPDATE jobs
            SET status = 'running', updated_at = NOW()
            WHERE id = (
                SELECT id FROM jobs
                WHERE status = 'pending'
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING paper_id
            """,
        )
        row = await result.fetchone()
        await conn.commit()
    return str(row[0]) if row else None


async def _worker_loop(semaphore: asyncio.Semaphore) -> None:
    """Continuously poll for pending jobs and dispatch them."""
    while True:
        try:
            paper_id = await _claim_job()
            if paper_id:
                async with semaphore:
                    await run_verification(paper_id)
            else:
                await asyncio.sleep(settings.verification_poll_interval)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Worker loop error: {e}")
            await asyncio.sleep(settings.verification_poll_interval)


async def start_worker() -> None:
    """Start the background worker loop. Called once at app startup."""
    global _worker_task
    semaphore = asyncio.Semaphore(settings.verification_workers)
    _worker_task = asyncio.create_task(_worker_loop(semaphore))
    logger.info(
        f"Verification worker started (concurrency={settings.verification_workers}, "
        f"poll_interval={settings.verification_poll_interval}s)"
    )


async def stop_worker() -> None:
    """Cancel the worker loop. Called at app shutdown."""
    global _worker_task
    if _worker_task:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
