import logging
from datetime import datetime, timezone

from graphiti_core.nodes import EntityNode
from graphiti_core.edges import EntityEdge

logger = logging.getLogger(__name__)

AGENT_GROUP_ID = "agents"


async def add_agent_node(graphiti, agent_id, type, domain, model) -> str | None:
    """Create ONE Agent identity node. Mirrors add_claim_node. Returns node UUID or None."""
    now = datetime.now(timezone.utc)
    node = EntityNode(
        name=f"{type}:{domain}",
        labels=["Agent", type],
        summary=f"{type} agent for {domain} ({model})",
        attributes={
            "agent_id": agent_id,
            "type": type,
            "domain": domain,
            "model": model,
            "status": "active",
            "born_at": now.isoformat(),
        },
        group_id=AGENT_GROUP_ID,
        created_at=now,
    )
    try:
        await node.generate_name_embedding(graphiti.embedder)
        await node.save(graphiti.driver)
        return str(node.uuid)
    except Exception as e:
        logger.error("add_agent_node failed for %s: %s", agent_id, e)
        return None


async def add_retirement_edge(graphiti, agent_node_uuid, legacy_summary) -> bool:
    """Append a RETIRED self-edge to an existing Agent node (traceability only —
    authoritative status lives in the civ DB). Mirrors add_stance_edge."""
    now = datetime.now(timezone.utc)
    fact = f"agent {agent_node_uuid} retired"
    if legacy_summary:
        fact += f": {legacy_summary}"
    edge = EntityEdge(
        name="RETIRED",
        fact=fact,
        source_node_uuid=agent_node_uuid,
        target_node_uuid=agent_node_uuid,
        group_id=AGENT_GROUP_ID,
        created_at=now,
        attributes={"retired_at": now.isoformat(), "legacy_summary": legacy_summary},
    )
    try:
        # Neo4j writes the fact vector unconditionally — missing embedding null-crashes save.
        await edge.generate_embedding(graphiti.embedder)
        await edge.save(graphiti.driver)
        return True
    except Exception as e:
        logger.error("add_retirement_edge for %s failed: %s", agent_node_uuid, e)
        return False
