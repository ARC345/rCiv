import logging

logger = logging.getLogger(__name__)


async def get_current_constitution(institution: str, graphiti) -> dict | None:
    # TODO: implement Graphiti/Neo4j query
    # MATCH (e:Episodic {group_id: 'constitution', name: $name})
    # RETURN e.content ORDER BY e.valid_at DESC LIMIT 1
    logger.debug(f"get_current_constitution stub called for {institution}")
    return None


async def get_all_constitutions(graphiti) -> list[dict]:
    # TODO: implement Graphiti/Neo4j query for all constitution episodes
    logger.debug("get_all_constitutions stub called")
    return []


async def ingest_constitution_episode(
    institution: str,
    content: dict,
    graphiti,
    paper_id: str | None = None,
) -> None:
    # TODO: call graphiti.add_episode with group_id='constitution', name=f'constitution:{institution}'
    logger.info(f"ingest_constitution_episode stub called for {institution} (paper_id={paper_id})")
