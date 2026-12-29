"""Background worker: takes jobs from PostgreSQL and runs them one at a time.

Resolution must be serial. Two equal claims that resolve at the same time do not see each
other, so both would become canonical. An advisory lock and the "no running job" condition
keep this true across processes, for example when two releases overlap.

A running job holds a lease, which a heartbeat renews. If the process stops, the lease
expires and the job goes back to the queue. A failed job runs again after a delay, until
it has used JOB_MAX_ATTEMPTS.
"""

import asyncio
import logging

from backend.config import settings
from backend.constants import (
    JOB_HEARTBEAT_SECONDS,
    JOB_LEASE_SECONDS,
    JOB_MAX_ATTEMPTS,
    JOB_RETRY_BASE_SECONDS,
    JOB_TIMEOUT_SECONDS,
)
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
_worker_task: asyncio.Task | None = None

_QUEUE_LOCK = 0x72436976  # "rCiv": serializes the job claim across processes


async def _claim_job():
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_QUEUE_LOCK,))
        await conn.execute(
            """
            UPDATE jobs SET
                status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'pending' END,
                last_error = 'interrupted: the lease expired', updated_at = NOW()
            WHERE status='running' AND updated_at < NOW() - make_interval(secs => %s)
            """,
            (JOB_MAX_ATTEMPTS, JOB_LEASE_SECONDS),
        )
        row = await (
            await conn.execute(
                """
                UPDATE jobs SET status='running', attempts=attempts+1, updated_at=NOW()
                WHERE id = (SELECT id FROM jobs
                            WHERE status='pending' AND run_after <= NOW()
                            ORDER BY created_at LIMIT 1)
                  AND NOT EXISTS (SELECT 1 FROM jobs WHERE status='running')
                RETURNING id, claim_id, job_type, attempts
                """
            )
        ).fetchone()
    return (str(row[0]), str(row[1]), row[2], row[3]) if row else None


async def _update_job(job_id: str, assignments: str, params: tuple = ()) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            f"UPDATE jobs SET {assignments}, updated_at=NOW() "
            "WHERE id=%s AND status='running'",
            (*params, job_id),
        )


async def _heartbeat(job_id: str) -> None:
    while True:
        await asyncio.sleep(JOB_HEARTBEAT_SECONDS)
        try:
            await _update_job(job_id, "status='running'")
        except Exception as e:
            logger.warning("job %s heartbeat failed: %s", job_id, e)


async def _record_failure(job_id: str, attempts: int, error: Exception) -> None:
    message = f"{type(error).__name__}: {error}"[:1000]
    if attempts >= JOB_MAX_ATTEMPTS:
        logger.error("job %s failed permanently: %s", job_id, message)
        await _update_job(job_id, "status='failed', last_error=%s", (message,))
        return
    delay = JOB_RETRY_BASE_SECONDS * 2 ** (attempts - 1)
    logger.warning("job %s failed, next attempt in %ds: %s", job_id, delay, message)
    await _update_job(
        job_id,
        "status='pending', last_error=%s, run_after=NOW() + make_interval(secs => %s)",
        (message, delay),
    )


async def _run_job(job_id: str, claim_id: str, job_type: str, attempts: int) -> None:
    heartbeat = asyncio.create_task(_heartbeat(job_id))
    try:
        if job_type != "resolve":
            raise ValueError(f"unknown job type {job_type!r}")
        from backend.resolve import run_resolve

        await asyncio.wait_for(run_resolve(claim_id), JOB_TIMEOUT_SECONDS)
        await _update_job(job_id, "status='completed', last_error=NULL")
    except asyncio.CancelledError:
        # Clean shutdown: give the job back now, and do not count this attempt.
        await _update_job(job_id, "status='pending', attempts=attempts-1")
        raise
    except Exception as e:
        await _record_failure(job_id, attempts, e)
    finally:
        heartbeat.cancel()


async def _worker_loop() -> None:
    while True:
        try:
            job = await _claim_job()
            if job is None:
                await asyncio.sleep(settings.worker_poll_interval)
                continue
            await _run_job(*job)
            await asyncio.sleep(settings.resolve_job_delay)
        except Exception as e:
            logger.error("worker loop error: %s", e)
            await asyncio.sleep(settings.worker_poll_interval)


def worker_alive() -> bool:
    return _worker_task is not None and not _worker_task.done()


async def start_worker() -> None:
    global _worker_task
    _worker_task = asyncio.create_task(_worker_loop())
    logger.info("worker started")


async def stop_worker() -> None:
    global _worker_task
    if _worker_task:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
