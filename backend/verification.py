"""
Verification background job.

Orchestrates PeerReviewAgent + AdversarialAgent, applies confidence scoring,
and records results in the jobs table.
"""

import asyncio
import json
import logging

from backend.agents.adversarial import AdversarialAgent
from backend.agents.peer_review import PeerReviewAgent
from backend.constitution.amend import apply_amendment, flag_for_human_review
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.confidence import assign_tags, update_confidence

logger = logging.getLogger(__name__)


async def _create_job(paper_id: str, job_type: str) -> str:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "INSERT INTO jobs (paper_id, job_type, status) VALUES (%s, %s, 'running') RETURNING id",
            (paper_id, job_type),
        )
        row = await result.fetchone()
        await conn.commit()
        return str(row[0])


async def _complete_job(job_id: str, result: dict) -> None:
    import json

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET status = 'completed', result = %s, updated_at = NOW() WHERE id = %s",
            (json.dumps(result), job_id),
        )
        await conn.commit()


async def _fail_job(job_id: str, error: str) -> None:
    import json

    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET status = 'failed', result = %s, updated_at = NOW() WHERE id = %s",
            (json.dumps({"error": error}), job_id),
        )
        await conn.commit()


async def _fetch_paper(paper_id: str) -> dict | None:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT title, hypothesis, methodology, findings, domain FROM papers WHERE id = %s",
            (paper_id,),
        )
        row = await result.fetchone()
    if row is None:
        return None
    return {
        "title": row[0],
        "hypothesis": row[1],
        "methodology": row[2],
        "findings": row[3],
        "domain": row[4],
    }


async def _fetch_amendment_patch(paper_id: str) -> dict | None:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT amendment_patch FROM papers WHERE id = %s", (paper_id,)
        )
        row = await result.fetchone()
    if row is None or row[0] is None:
        return None
    return row[0] if isinstance(row[0], dict) else json.loads(row[0])


async def run_verification(paper_id: str) -> None:
    """
    Run peer review + adversarial evaluation for a paper.
    Updates confidence score and tags. Logs job result.
    Designed to run as a background task (asyncio.create_task).
    """
    job_id = await _create_job(paper_id, "verification")
    try:
        paper = await _fetch_paper(paper_id)
        if paper is None:
            await _fail_job(job_id, f"Paper {paper_id} not found")
            return

        peer_agent = PeerReviewAgent()
        adv_agent = AdversarialAgent()

        peer_result, adv_result = await asyncio.gather(
            peer_agent.run(paper_id, **paper),
            adv_agent.run(paper_id, **paper),
        )

        total_delta = peer_result["confidence_delta"] + adv_result["confidence_delta"]
        new_score = await update_confidence(paper_id, total_delta)
        status, tags = await assign_tags(paper_id, new_score)

        if status == "verified" and "constitutional-amendment" in tags:
            patch_data = await _fetch_amendment_patch(paper_id)
            if patch_data:
                graphiti = await get_graphiti()
                tier = patch_data.get("adoption_tier", "human")
                if tier == "auto":
                    await apply_amendment(
                        target_institution=patch_data["target_institution"],
                        patch_ops=patch_data["patch"],
                        paper_id=paper_id,
                        graphiti=graphiti,
                    )
                else:
                    await flag_for_human_review(
                        paper_id=paper_id,
                        target_institution=patch_data["target_institution"],
                        target_field=patch_data.get("target_field"),
                        patch_ops=patch_data["patch"],
                    )

        job_result = {
            "peer_review": peer_result,
            "adversarial": adv_result,
            "confidence_delta": total_delta,
            "new_score": new_score,
            "status": status,
            "tags": tags,
        }
        await _complete_job(job_id, job_result)
        logger.info(
            f"Verification complete for paper {paper_id}: score={new_score:.2f}, status={status}"
        )

    except Exception as e:
        logger.error(f"Verification failed for paper {paper_id}: {e}")
        await _fail_job(job_id, str(e))
