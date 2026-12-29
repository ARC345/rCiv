import logging
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

# Stance verdicts that materialize as a directed edge between two claim nodes.
# Equivalence is handled by MERGING (no edge); QUALIFIES is intentionally absent.
# `cites` is a provenance relation (claim references another claim), kept here so
# the worker can record it through the same edge path.
STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "supersedes": "SUPERSEDES",
    "cites": "CITES",
}

GROUP_ID = "claims"


def _stable_uuid(*parts: str) -> str:
    """Same input, same ID: Graphiti saves with MERGE on the uuid, so a retry or a
    challenge updates the node or edge and does not add a duplicate."""
    return str(uuid5(NAMESPACE_URL, "rciv:" + ":".join(str(p) for p in parts)))


async def add_claim_node(
    graphiti, claim_text, claim_type, claim_id, confidence
) -> str | None:
    """Create ONE canonical claim node. No add_triplet / no embedding dedup — identity is
    resolved by the worker before this is ever called. Returns node UUID or None."""
    now = datetime.now(timezone.utc)
    node = EntityNode(
        uuid=_stable_uuid("claim", claim_id),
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
    graphiti, source_claim_uuid, target_claim_uuid, stance, fact: str | None = None
) -> bool:
    """Directed edge between two existing claim NODES. `stance` in STANCE_TO_RELATION.

    `fact` should be a human-readable statement of the relation (claim texts, not
    UUIDs) — it is embedded and feeds Graphiti's hybrid edge search.

    Precondition: both UUIDs name nodes the caller (the resolve worker) has already
    created/confirmed. Returns True when the save call succeeds — not a guarantee the
    edge was materialized (Graphiti MERGEs after matching both endpoints), so callers
    must uphold the precondition. Returns False for an unknown stance or a save error."""
    relation = STANCE_TO_RELATION.get(stance)
    if relation is None:
        logger.warning("No edge relation for stance %r — skipping", stance)
        return False
    now = datetime.now(timezone.utc)
    edge = EntityEdge(
        uuid=_stable_uuid("edge", source_claim_uuid, relation, target_claim_uuid),
        name=relation,
        fact=fact or f"{source_claim_uuid} {relation.lower()} {target_claim_uuid}",
        source_node_uuid=source_claim_uuid,
        target_node_uuid=target_claim_uuid,
        group_id=GROUP_ID,
        created_at=now,
        attributes={"stance": stance},
    )
    try:
        # Neo4j writes the fact vector unconditionally — a missing embedding
        # null-crashes setRelationshipVectorProperty on save.
        await edge.generate_embedding(graphiti.embedder)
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


async def count_stance_edges(graphiti, node_uuid: str) -> tuple[int, int]:
    """Return (supporting, contradicting) confidence-evidence counts for a claim node.

    Support is DIRECTIONAL — only inbound SUPPORTS count (a claim is corroborated by
    claims that point at it). Contradiction is SYMMETRIC — a claim is party to a conflict
    regardless of edge direction, so CONTRADICTS edges are counted in both directions.
    This keeps recompute's `conflicting` tag consistent with resolve._tag_conflicting,
    which flags both claims in a contradicting pair. SUPERSEDES / CITES are excluded.
    """
    query = """
    MATCH (x:Entity {uuid: $uuid})
    OPTIONAL MATCH (c:Entity)-[s:RELATES_TO]->(x) WHERE s.name = 'SUPPORTS'
    WITH x, count(s) AS supporting
    OPTIONAL MATCH (x)-[k:RELATES_TO]-(:Entity) WHERE k.name = 'CONTRADICTS'
    RETURN supporting, count(k) AS contradicting
    """
    result = await graphiti.driver.execute_query(query, uuid=node_uuid)
    try:
        records = result.records
    except AttributeError:
        records, _, _ = result
    if not records:
        return 0, 0
    rec = records[0]
    return rec["supporting"], rec["contradicting"]
