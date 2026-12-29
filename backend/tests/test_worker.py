"""Job queue: recovery, retry, serial execution and clean shutdown."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend import worker
from backend.constants import JOB_LEASE_SECONDS, JOB_MAX_ATTEMPTS
from backend.db.postgres import get_pool


async def _sql(query, params=()):
    pool = await get_pool()
    async with pool.connection() as conn:
        cur = await conn.execute(query, params)
        return await cur.fetchone() if cur.description else None


@pytest.fixture
async def queue(db_available):
    await _sql("DELETE FROM jobs")
    yield
    await _sql("DELETE FROM jobs")


async def _job(status="pending", attempts=0, age=0):
    claim = await _sql(
        "INSERT INTO claims (text, claim_type) VALUES ('job', 'empirical') RETURNING id"
    )
    row = await _sql(
        "INSERT INTO jobs (claim_id, job_type, status, attempts, updated_at) "
        "VALUES (%s, 'resolve', %s, %s, NOW() - make_interval(secs => %s)) RETURNING id",
        (claim[0], status, attempts, age),
    )
    return str(row[0])


async def _state(job_id):
    return await _sql(
        "SELECT status, attempts, last_error, run_after > NOW() FROM jobs WHERE id=%s",
        (job_id,),
    )


def _resolve(**kw):
    return patch("backend.resolve.run_resolve", new=AsyncMock(**kw))


async def test_success_completes_job(queue):
    job_id = await _job()
    with _resolve():
        await worker._run_job(*await worker._claim_job())
    assert (await _state(job_id))[0] == "completed"


async def test_failure_is_retried_after_a_delay(queue):
    job_id = await _job()
    with _resolve(side_effect=RuntimeError("neo4j down")):
        await worker._run_job(*await worker._claim_job())
    status, attempts, error, delayed = await _state(job_id)
    assert (status, attempts, delayed) == ("pending", 1, True)
    assert "neo4j down" in error
    assert await worker._claim_job() is None  # not before the delay


async def test_last_attempt_fails_permanently(queue):
    job_id = await _job(attempts=JOB_MAX_ATTEMPTS - 1)
    with _resolve(side_effect=RuntimeError("down")):
        await worker._run_job(*await worker._claim_job())
    assert (await _state(job_id))[0] == "failed"


async def test_interrupted_job_is_recovered(queue):
    job_id = await _job(status="running", attempts=1, age=JOB_LEASE_SECONDS + 5)
    claimed = await worker._claim_job()
    assert claimed[0] == job_id and claimed[3] == 2


async def test_interrupted_job_does_not_loop_forever(queue):
    job_id = await _job("running", JOB_MAX_ATTEMPTS, JOB_LEASE_SECONDS + 5)
    assert await worker._claim_job() is None
    assert (await _state(job_id))[0] == "failed"


async def test_only_one_job_runs_at_a_time(queue):
    await _job()
    await _job()
    claimed = await asyncio.gather(*(worker._claim_job() for _ in range(4)))
    assert sum(c is not None for c in claimed) == 1


async def test_shutdown_returns_the_job(queue):
    job_id = await _job()
    started = asyncio.Event()

    async def slow(_claim_id):
        started.set()
        await asyncio.sleep(60)

    with patch("backend.resolve.run_resolve", new=slow):
        await worker.start_worker()
        await asyncio.wait_for(started.wait(), 5)
        assert worker.worker_alive()
        await worker.stop_worker()
    assert (await _state(job_id))[:2] == ("pending", 0)
