import json
import logging
from pathlib import Path

from backend.constitution.schema import ConstitutionNode
from backend.constitution.store import ingest_constitution_episode
from backend.db.graphiti_client import get_graphiti

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).parent / "data"
_INSTITUTIONS = ["preamble", "hospital", "job_board", "researcher"]


async def seed_constitution() -> None:
    graphiti = await get_graphiti()
    for institution in _INSTITUTIONS:
        path = _DATA_DIR / f"{institution}.json"
        content = json.loads(path.read_text())
        ConstitutionNode(**content)  # validate schema
        await ingest_constitution_episode(institution, content, graphiti)
        logger.info(f"Seeded constitution: {institution}")
    logger.info("Constitution seed complete")


if __name__ == "__main__":
    import asyncio
    from backend.db.graphiti_client import init_graphiti

    async def main():
        await init_graphiti()
        await seed_constitution()

    asyncio.run(main())
