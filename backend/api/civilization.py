from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.db.graphiti_client import get_graphiti
from backend.db.agents_graph import add_agent_node, add_retirement_edge

router = APIRouter(prefix="/civilization", tags=["civilization"])


class AgentIdentity(BaseModel):
    agent_id: str
    type: str
    domain: str
    model: str


class RetireBody(BaseModel):
    legacy_summary: str | None = None


# TODO(M3 auth): privileged — must require an admin/shared-secret key before the
# civ is extracted to its own repo. This is the first graph-write path open to an
# external service (see spec §7).
@router.post("/agents", status_code=201)
async def write_agent_identity(agent: AgentIdentity):
    g = await get_graphiti()
    node_uuid = await add_agent_node(
        g, agent.agent_id, agent.type, agent.domain, agent.model
    )
    if node_uuid is None:
        raise HTTPException(502, "graph write failed")
    return {"node_uuid": node_uuid}


@router.post("/agents/{node_uuid}/retire")
async def retire_agent_identity(node_uuid: str, body: RetireBody):
    g = await get_graphiti()
    ok = await add_retirement_edge(g, node_uuid, body.legacy_summary)
    if not ok:
        raise HTTPException(502, "graph retirement write failed")
    return {"node_uuid": node_uuid}
