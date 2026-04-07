from graphiti_core import Graphiti
from graphiti_core.llm_client.groq_client import GroqClient
from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.embedder.client import EmbedderClient
from graphiti_core.cross_encoder.client import CrossEncoderClient
from backend.config import settings

_graphiti: Graphiti | None = None

# Must match the output dimension of the chosen embedding model.
# nomic-embed-text = 768, text-embedding-3-small = 1536, voyage-3.5-lite = 1024.
# Update this when replacing StubEmbedder with a real embedder.
EMBED_DIM = 768  # default to nomic-embed-text target


class StubEmbedder(EmbedderClient):
    """Stub embedder — returns zero vectors. Replace with real embedder when ready."""

    async def create(self, input_data) -> list[float]:
        return [0.0] * EMBED_DIM

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        return [[0.0] * EMBED_DIM for _ in input_data_list]


class StubCrossEncoder(CrossEncoderClient):
    """Stub cross-encoder — returns equal scores. Replace with real reranker when ready."""

    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        return [(p, 1.0) for p in passages]


async def init_graphiti() -> Graphiti:
    global _graphiti
    if _graphiti is not None:
        return _graphiti
    llm_client = GroqClient(
        LLMConfig(
            api_key=settings.groq_api_key,
            model=settings.llm_model.removeprefix("groq/"),
        )
    )
    _graphiti = Graphiti(
        settings.neo4j_uri,
        settings.neo4j_user,
        settings.neo4j_password,
        llm_client=llm_client,
        embedder=StubEmbedder(),
        cross_encoder=StubCrossEncoder(),
    )
    await _graphiti.build_indices_and_constraints()
    return _graphiti


async def get_graphiti() -> Graphiti:
    if _graphiti is None:
        return await init_graphiti()
    return _graphiti


async def close_graphiti():
    global _graphiti
    if _graphiti is not None:
        await _graphiti.close()
        _graphiti = None
