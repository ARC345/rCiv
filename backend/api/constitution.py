import json
import logging
from fastapi import APIRouter, HTTPException

from backend.constitution.amend import apply_amendment
from backend.constitution.store import get_current_constitution, get_all_constitutions
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/constitution", tags=["constitution"])


async def _fetch_pending_amendments() -> list[dict]:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            SELECT id, paper_id, target_institution, target_field,
                   patch, adoption_tier, status, created_at
            FROM pending_amendments
            WHERE status = 'pending'
            ORDER BY created_at
            """
        )
        rows = await result.fetchall()
    return [
        {
            "id": str(r[0]),
            "paper_id": str(r[1]),
            "target_institution": r[2],
            "target_field": r[3],
            "patch": r[4] if isinstance(r[4], list) else json.loads(r[4]),
            "adoption_tier": r[5],
            "status": r[6],
            "created_at": r[7].isoformat(),
        }
        for r in rows
    ]


async def _fetch_amendment_by_id(amendment_id: str) -> dict | None:
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT id, paper_id, target_institution, target_field, patch "
            "FROM pending_amendments WHERE id = %s",
            (amendment_id,),
        )
        row = await result.fetchone()
    if row is None:
        return None
    return {
        "id": str(row[0]),
        "paper_id": str(row[1]),
        "target_institution": row[2],
        "target_field": row[3],
        "patch": row[4] if isinstance(row[4], list) else json.loads(row[4]),
    }


async def _mark_amendment_approved(amendment_id: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE pending_amendments SET status = 'approved' WHERE id = %s",
            (amendment_id,),
        )
        await conn.commit()


# IMPORTANT: /amendments/pending must be declared BEFORE /{institution}
# to prevent FastAPI matching "amendments" as the institution path param

@router.get("")
async def list_constitutions():
    graphiti = await get_graphiti()
    return await get_all_constitutions(graphiti)


@router.get("/amendments/pending")
async def list_pending_amendments():
    return await _fetch_pending_amendments()


@router.post("/amendments/{amendment_id}/approve")
async def approve_amendment(amendment_id: str):
    amendment = await _fetch_amendment_by_id(amendment_id)
    if amendment is None:
        raise HTTPException(status_code=404, detail="Amendment not found")
    graphiti = await get_graphiti()
    updated = await apply_amendment(
        target_institution=amendment["target_institution"],
        patch_ops=amendment["patch"],
        paper_id=amendment["paper_id"],
        graphiti=graphiti,
    )
    await _mark_amendment_approved(amendment_id)
    return {"status": "applied", "updated": updated}


@router.get("/{institution}")
async def get_institution_constitution(institution: str):
    graphiti = await get_graphiti()
    node = await get_current_constitution(institution, graphiti)
    if node is None:
        raise HTTPException(status_code=404, detail=f"No constitution found for '{institution}'")
    return node
