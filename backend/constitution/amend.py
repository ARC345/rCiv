import json
import logging

import jsonpatch
from graphiti_core import Graphiti

from backend.constitution.store import get_current_constitution, ingest_constitution_episode
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)


async def apply_amendment(
    target_institution: str,
    patch_ops: list[dict],
    paper_id: str,
    graphiti: Graphiti,
) -> dict:
    current = await get_current_constitution(target_institution, graphiti)
    if current is None:
        raise ValueError(f"Constitution for '{target_institution}' not found")
    patch = jsonpatch.JsonPatch(patch_ops)
    updated = patch.apply(current)
    await ingest_constitution_episode(target_institution, updated, graphiti, paper_id=paper_id)
    logger.info(f"Auto-applied amendment to {target_institution} from paper {paper_id}")
    return updated


async def flag_for_human_review(
    paper_id: str,
    target_institution: str,
    target_field: str | None,
    patch_ops: list[dict],
) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO pending_amendments
                (paper_id, target_institution, target_field, patch, adoption_tier)
            VALUES (%s, %s, %s, %s, 'human')
            """,
            (paper_id, target_institution, target_field, json.dumps(patch_ops)),
        )
        await conn.commit()
    logger.info(f"Flagged human-tier amendment from paper {paper_id} for {target_institution}")
