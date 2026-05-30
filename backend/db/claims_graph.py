import logging
from datetime import datetime, timezone

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

# Equivalence is handled by MERGING (no edge). QUALIFIES is intentionally absent.
STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "supersedes": "SUPERSEDES",
    "cites": "CITES",
}

GROUP_ID = "claims"


async def add_claim_node(
    graphiti, claim_text, claim_type, claim_id, confidence
) -> str | None:
    """Create ONE canonical claim node. No add_triplet / no embedding dedup — identity is
    resolved by the worker before this is ever called. Returns node UUID or None."""
    now = datetime.now(timezone.utc)
    node = EntityNode(
        name=claim_text,
        labels=["Claim", claim_type],
        summary=claim_text,
        attributes={
            "claim_id": str(claim_id),
            "claim_type": claim_type,
            "confidence": confidence,
        },
        group_id=GROUP_ID,
        created_at=now,
    )
    try:
        await node.generate_name_embedding(graphiti.embedder)
        await node.save(graphiti.driver)
        return str(node.uuid)
    except Exception as e:
        logger.error("add_claim_node failed for claim %s: %s", claim_id, e)
        return None


async def add_stance_edge(
    graphiti, source_claim_uuid, target_claim_uuid, stance
) -> bool:
    """Directed edge between two existing claim NODES. `stance` in {supports, contradicts, supersedes}."""
    relation = STANCE_TO_RELATION.get(stance)
    if relation is None:
        logger.warning("No edge relation for stance %r — skipping", stance)
        return False
    now = datetime.now(timezone.utc)
    edge = EntityEdge(
        name=relation,
        fact=f"{source_claim_uuid} {relation.lower()} {target_claim_uuid}",
        source_node_uuid=source_claim_uuid,
        target_node_uuid=target_claim_uuid,
        group_id=GROUP_ID,
        created_at=now,
        attributes={"stance": stance},
    )
    try:
        await edge.save(graphiti.driver)
        return True
    except Exception as e:
        logger.error(
            "add_stance_edge %s %s→%s failed: %s",
            relation,
            source_claim_uuid,
            target_claim_uuid,
            e,
        )
        return False
