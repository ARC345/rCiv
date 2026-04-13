import logging
from datetime import datetime, timezone

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "qualifies": "QUALIFIES",
}


async def add_claim_to_graph(
    graphiti,
    paper_id: str,
    paper_title: str,
    claim_text: str,
    claim_type: str,
    stance: str,
) -> str | None:
    """
    Add a claim proposition node and a stance edge from the paper to the graph.

    Returns the claim node UUID, or None if the operation failed.

    Graphiti's add_triplet handles:
    - name_embedding-based entity deduplication (same proposition → merged node)
    - fact_embedding on the edge for semantic search
    - Temporal edge management
    """
    relation = STANCE_TO_RELATION.get(stance, "SUPPORTS")
    now = datetime.now(timezone.utc)

    source_node = EntityNode(
        name=f"{paper_title} (paper:{paper_id})",
        labels=["Paper"],
        summary=f"Research paper: {paper_title}",
        attributes={"paper_id": paper_id},
        created_at=now,
        group_id="papers",
    )

    target_node = EntityNode(
        name=claim_text,
        labels=["Claim", claim_type],
        summary=claim_text,
        attributes={"claim_type": claim_type},
        created_at=now,
        group_id="claims",
    )

    edge = EntityEdge(
        name=relation,
        fact=f'Paper "{paper_title}" {relation.lower()} the claim: {claim_text}',
        source_node_uuid=source_node.uuid,
        target_node_uuid=target_node.uuid,
        created_at=now,
        group_id="claims",
        attributes={"paper_id": paper_id, "stance": stance, "claim_type": claim_type},
    )

    try:
        await graphiti.add_triplet(source_node, edge, target_node)
        return target_node.uuid
    except Exception as e:
        logger.error("Failed to add claim triplet for paper %s: %s", paper_id, e)
        return None
