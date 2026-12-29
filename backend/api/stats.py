"""Live platform telemetry — /stats (JSON aggregates) + /dashboard (static panel)."""

import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from backend.auth import require_role
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)
router = APIRouter(tags=["stats"])

_DASHBOARD = Path(__file__).parent.parent / "static" / "dashboard.html"


async def _group_counts(conn, sql, params=()) -> dict:
    rows = await (await conn.execute(sql, params)).fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


async def _scalar(conn, sql, params=()) -> int:
    return int((await (await conn.execute(sql, params)).fetchone())[0])


async def _graph_stats() -> dict | None:
    """Best-effort Neo4j counts — never fails the endpoint."""
    try:
        graphiti = await get_graphiti()
        recs, _, _ = await graphiti.driver.client.execute_query(
            "MATCH (n:Entity {group_id: $gid}) RETURN count(n) AS c", gid="claims"
        )
        nodes = int(recs[0]["c"])
        recs, _, _ = await graphiti.driver.client.execute_query(
            "MATCH ()-[r:RELATES_TO {group_id: $gid}]->() "
            "RETURN r.name AS name, count(*) AS c",
            gid="claims",
        )
        return {"nodes": nodes, "edges": {r["name"]: int(r["c"]) for r in recs}}
    except Exception as e:
        logger.warning("graph stats unavailable: %s", e)
        return None


@router.get("/stats", dependencies=[Depends(require_role("viewer"))])
async def get_stats():
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            by_status = await _group_counts(
                conn, "SELECT status, COUNT(*) FROM claims GROUP BY status"
            )
            by_type = await _group_counts(
                conn, "SELECT claim_type, COUNT(*) FROM claims GROUP BY claim_type"
            )
            conflicting = await _scalar(
                conn, "SELECT COUNT(*) FROM claims WHERE 'conflicting' = ANY(tags)"
            )
            arxiv_seed = await _scalar(
                conn, "SELECT COUNT(*) FROM claims WHERE 'arxiv-seed' = ANY(tags)"
            )
            sources_total = await _scalar(conn, "SELECT COUNT(*) FROM sources")
            sources_arxiv = await _scalar(
                conn, "SELECT COUNT(*) FROM sources WHERE source_type = 'arxiv'"
            )
            jobs = await _group_counts(
                conn, "SELECT status, COUNT(*) FROM jobs GROUP BY status"
            )
            merges = await _scalar(conn, "SELECT COUNT(*) FROM claim_merges")
    except Exception as e:
        logger.error("get_stats failed: %s", e)
        raise HTTPException(500, "Failed to compute stats")

    return {
        "claims": {
            "total": sum(by_status.values()),
            "by_status": by_status,
            "by_type": by_type,
            "conflicting": conflicting,
            "arxiv_seed": arxiv_seed,
        },
        "sources": {"total": sources_total, "arxiv": sources_arxiv},
        "jobs": jobs,
        "merges": merges,
        "graph": await _graph_stats(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/dashboard", include_in_schema=False)
async def dashboard():
    return FileResponse(_DASHBOARD, media_type="text/html")
