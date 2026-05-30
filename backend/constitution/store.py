"""
Constitution storage — Graphiti-backed persistent store for the civilization constitution.

Provides:
- get_current_constitution: fetch the latest episode for a given institution
- get_all_constitutions: fetch the latest episode for every institution
- ingest_constitution_episode: write a new constitution episode (seed or amendment)
"""
import json
import logging
from datetime import datetime, timezone

from graphiti_core.nodes import EpisodeType

logger = logging.getLogger(__name__)

# Each institution's constitution is stored as an Episodic node in Neo4j with:
#   group_id = 'constitution'
#   name = f'constitution:{institution}'
#   content = JSON-serialized institution constitution dict
#   valid_at = timestamp of the episode
#
# Multiple episodes per institution are kept (amendment history).
# get_current_constitution returns the most recent one.


async def get_current_constitution(institution: str, graphiti) -> dict | None:
    """Return the latest constitution episode for *institution*, or None."""
    name = f"constitution:{institution}"
    records, _, _ = await graphiti._driver.execute_query(
        """
        MATCH (e:Episodic {group_id: 'constitution', name: $name})
        RETURN e.content AS content
        ORDER BY e.valid_at DESC
        LIMIT 1
        """,
        name=name,
    )
    if not records:
        logger.debug("No constitution found for '%s'", institution)
        return None
    raw = records[0].get("content")
    if raw is None:
        return None
    if isinstance(raw, str):
        return json.loads(raw)
    # Already a dict/list from the driver
    return raw


async def get_all_constitutions(graphiti) -> list[dict]:
    """Return the latest constitution episode for every known institution.

    Because Neo4j doesn't support simple DISTINCT + ORDER BY over a map property,
    we fetch all constitution episodes and keep only the latest per institution
    in application code.
    """
    records, _, _ = await graphiti._driver.execute_query(
        """
        MATCH (e:Episodic {group_id: 'constitution'})
        RETURN e.name AS name, e.content AS content, e.valid_at AS valid_at
        ORDER BY e.valid_at DESC
        """,
    )

    seen: set[str] = set()
    result: list[dict] = []
    for record in records:
        name: str | None = record.get("name")
        if name is None:
            continue
        # name is "constitution:<institution>"
        if name in seen:
            continue
        seen.add(name)
        raw = record.get("content")
        content = json.loads(raw) if isinstance(raw, str) else raw
        if content is not None:
            result.append(content)

    logger.debug("Returned %d constitution(s)", len(result))
    return result


async def ingest_constitution_episode(
    institution: str,
    content: dict,
    graphiti,
    paper_id: str | None = None,
) -> None:
    """Write a new constitution episode to Graphiti.

    Parameters
    ----------
    institution : str
        Institution name (e.g. 'hospital', 'preamble', 'job_board', 'researcher').
    content : dict
        The full constitution content for this institution (validated by
        ConstitutionNode before calling).
    graphiti : Graphiti
        Initialised Graphiti client.
    paper_id : str | None
        If this episode is an amendment, the paper that proposed it.
    """
    source_description = (
        f"Constitution seed — {institution}"
        if paper_id is None
        else f"Constitution amendment for {institution} from paper {paper_id}"
    )

    await graphiti.add_episode(
        name=f"constitution:{institution}",
        episode_body=json.dumps(content),
        source=EpisodeType.json,
        source_description=source_description,
        reference_time=datetime.now(timezone.utc),
        group_id="constitution",
    )

    logger.info(
        "Ingested constitution episode for '%s' (paper_id=%s)",
        institution,
        paper_id,
    )
