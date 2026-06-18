from uuid import uuid4
from psycopg.types.json import Jsonb

from civilization.constitution.loader import load_constitution
from civilization.hospital.prompts import (
    render_constitution_section,
    render_system_prompt,
)


async def birth_agent(type, domain, model, client, *, conn) -> str:
    """Graph-first birth (spec §3). A graph-write failure persists nothing."""
    config = load_constitution()
    agent_type = config.agent_types.get(type)
    if agent_type is None:
        raise ValueError(f"agent type '{type}' not in constitution")

    resolved_model = model or agent_type.model.value
    section = render_constitution_section(config)
    prompt = render_system_prompt(agent_type, domain, section)
    agent_id = uuid4()

    # 1. Identity node into the platform graph (raises -> nothing persisted below)
    node_uuid = await client.write_agent_identity(
        str(agent_id), type, domain, resolved_model
    )

    # 2. Commit operational row + birth event
    await conn.execute(
        "INSERT INTO agents (id, type, domain, model, system_prompt, graphiti_node_uuid) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (agent_id, type, domain, resolved_model, prompt, node_uuid),
    )
    await conn.execute(
        "INSERT INTO agent_lifecycle (agent_id, event) VALUES (%s, 'born')",
        (agent_id,),
    )
    await conn.commit()  # pool is NOT autocommit — must commit
    return str(agent_id)


async def retire_agent(agent_id, legacy_summary, client, *, conn) -> None:
    result = await conn.execute(
        "SELECT graphiti_node_uuid FROM agents WHERE id = %s", (agent_id,)
    )
    row = await result.fetchone()
    if row is None:
        raise ValueError(f"agent '{agent_id}' not found")
    node_uuid = row[0]

    # graph-first (symmetry with birth); civ status flips only after the edge is written
    await client.retire_agent_identity(node_uuid, legacy_summary=legacy_summary)
    await conn.execute(
        "INSERT INTO agent_lifecycle (agent_id, event, details) VALUES (%s, 'retired', %s)",
        (agent_id, Jsonb({"legacy_summary": legacy_summary})),
    )
    await conn.commit()
