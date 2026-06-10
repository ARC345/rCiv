"""resolve(claim_id): identity resolution + edge inference for one claim.

1. retrieve similar canonical claim NODES (threshold-gated).
2. 4-way stance per candidate via ClaimStanceAgent.
3. equivalent (pending claim only, non-amendment) -> merge into canonical (tombstone).
4. else -> create node + write SUPPORTS/CONTRADICTS edges, tag [conflicting] on contradictions.
"""

import copy
import logging

from graphiti_core.search.search_config_recipes import NODE_HYBRID_SEARCH_RRF

from backend.agents.claim_stance import ClaimStanceAgent
from backend.config import settings
from backend.constants import STANCE_SIMILARITY_THRESHOLD
from backend.db.claims_graph import add_claim_node, add_stance_edge
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)


def _node_search_config(top_k: int):
    cfg = copy.deepcopy(NODE_HYBRID_SEARCH_RRF)
    cfg.limit = top_k
    node_cfg = getattr(cfg, "node_config", None)
    if node_cfg is not None and hasattr(node_cfg, "sim_min_score"):
        node_cfg.sim_min_score = STANCE_SIMILARITY_THRESHOLD
    return cfg


async def _emit(event, payload):
    try:
        from backend.events import emit

        await emit(event, payload)
    except Exception:
        pass


async def run_resolve(claim_id: str) -> None:
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT text, claim_type, confidence, status, graphiti_node_uuid, supersedes_id "
                "FROM claims WHERE id=%s",
                (claim_id,),
            )
        ).fetchone()
        if row is None:
            logger.error("resolve: claim %s not found", claim_id)
            return
        text, claim_type, confidence, status, node_uuid, supersedes_id = row
        # A merged claim is a terminal tombstone — never re-resolve it. Re-running
        # (e.g. a re-delivered job under at-least-once semantics) would otherwise
        # create a node and flip status back to 'resolved', resurrecting the merge.
        if status == "merged":
            logger.info("resolve: claim %s is merged (tombstone) — skipping", claim_id)
            return
        src = await (
            await conn.execute(
                "SELECT source_id FROM claim_sources WHERE claim_id=%s ORDER BY created_at LIMIT 1",
                (claim_id,),
            )
        ).fetchone()
        source_id = str(src[0]) if src else None

    is_first = status == "pending"

    # 1. retrieve candidate nodes
    try:
        graphiti = await get_graphiti()
        results = await graphiti.search_(
            query=text,
            config=_node_search_config(settings.resolve_top_k),
            group_ids=["claims"],
        )
        candidates = list(getattr(results, "nodes", []))
    except Exception as e:
        logger.warning(
            "resolve: graphiti unavailable for %s: %s — leaving pending", claim_id, e
        )
        return

    # 2. stance per candidate
    agent = ClaimStanceAgent()
    verdicts = []  # (cand_claim_id, cand_node_uuid, stance, cand_text)
    for node in candidates:
        cand_claim_id = (node.attributes or {}).get("claim_id")
        if cand_claim_id == claim_id:
            continue
        stance = await agent.run(claim_a=text, claim_b=node.name)
        verdicts.append((cand_claim_id, str(node.uuid), stance, node.name))

    # 3. equivalence merge — pending first-resolution only, never for amendments
    if is_first and supersedes_id is None:
        equiv = next((v for v in verdicts if v[2] == "equivalent"), None)
        if equiv:
            into_id = equiv[0]
            await _merge(
                pool, from_id=claim_id, into_id=into_id, model=settings.llm_model
            )
            await _emit(
                "claim.merged",
                {
                    "from": claim_id,
                    "into": into_id,
                    "source_id": source_id,
                    "verdict": "equivalent",
                },
            )
            return

    # 4. canonical branch — create node if absent
    if not node_uuid:
        node_uuid = await add_claim_node(
            graphiti=graphiti,
            claim_text=text,
            claim_type=claim_type,
            claim_id=claim_id,
            confidence=confidence,
        )
        if node_uuid:
            async with pool.connection() as conn:
                await conn.execute(
                    "UPDATE claims SET graphiti_node_uuid=%s, status='resolved', updated_at=NOW() WHERE id=%s",
                    (node_uuid, claim_id),
                )
                await conn.commit()
            await _emit(
                "claim.resolved",
                {"claim_id": claim_id, "graphiti_node_uuid": node_uuid},
            )
        else:
            logger.warning(
                "resolve: node creation failed for %s — leaving pending", claim_id
            )
            return

    # explicit SUPERSEDES edge for amendments
    if supersedes_id:
        async with pool.connection() as conn:
            old = await (
                await conn.execute(
                    "SELECT graphiti_node_uuid, text FROM claims WHERE id=%s",
                    (supersedes_id,),
                )
            ).fetchone()
        if old and old[0]:
            await add_stance_edge(
                graphiti,
                node_uuid,
                str(old[0]),
                "supersedes",
                fact=f'"{text}" supersedes "{old[1]}"',
            )
            await _emit(
                "claim.superseded",
                {"new_claim_id": claim_id, "superseded_claim_id": str(supersedes_id)},
            )

    # inferred SUPPORTS / CONTRADICTS edges
    for cand_claim_id, cand_uuid, stance, cand_text in verdicts:
        if stance == "supports":
            await add_stance_edge(
                graphiti,
                node_uuid,
                cand_uuid,
                "supports",
                fact=f'"{text}" supports "{cand_text}"',
            )
        elif stance == "contradicts":
            await add_stance_edge(
                graphiti,
                node_uuid,
                cand_uuid,
                "contradicts",
                fact=f'"{text}" contradicts "{cand_text}"',
            )
            await _tag_conflicting(pool, claim_id, cand_uuid)
            await _emit(
                "claim.conflict_detected",
                {"claim_id": claim_id, "conflicting_node_uuid": cand_uuid},
            )


async def _merge(pool, from_id: str, into_id: str, model: str) -> None:
    """Re-point the pending claim's single source row, log the merge, tombstone — one transaction."""
    async with pool.connection() as conn:
        await conn.execute(
            """
            UPDATE claim_sources cs SET claim_id=%s
            WHERE cs.claim_id=%s
              AND NOT EXISTS (SELECT 1 FROM claim_sources e
                              WHERE e.claim_id=%s AND e.source_id=cs.source_id)
            """,
            (into_id, from_id, into_id),
        )
        await conn.execute(
            "INSERT INTO claim_merges (from_claim_id, into_claim_id, verdict, model) VALUES (%s,%s,'equivalent',%s)",
            (from_id, into_id, model),
        )
        await conn.execute(
            "UPDATE claims SET status='merged', updated_at=NOW() WHERE id=%s",
            (from_id,),
        )
        await conn.commit()


async def _tag_conflicting(pool, claim_id: str, peer_node_uuid: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE claims SET tags=array_append(tags,'conflicting'), updated_at=NOW() "
            "WHERE id=%s AND NOT ('conflicting'=ANY(tags))",
            (claim_id,),
        )
        await conn.execute(
            "UPDATE claims SET tags=array_append(tags,'conflicting'), updated_at=NOW() "
            "WHERE graphiti_node_uuid=%s AND NOT ('conflicting'=ANY(tags))",
            (peer_node_uuid,),
        )
        await conn.commit()
    await _emit(
        "claim.tag_changed",
        {"claim_id": claim_id, "tag": "conflicting", "action": "added"},
    )
