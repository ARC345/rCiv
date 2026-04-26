import logging
from graphiti_core import Graphiti
from graphiti_core.llm_client.groq_client import GroqClient
from graphiti_core.llm_client.gemini_client import GeminiClient
from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.llm_client.client import Message, ModelSize
from graphiti_core.embedder.client import EmbedderClient
from graphiti_core.cross_encoder.client import CrossEncoderClient
from pydantic import BaseModel
from google import genai as google_genai
from backend.config import settings

logger = logging.getLogger(__name__)

_graphiti: Graphiti | None = None


class GeminiEmbedder(EmbedderClient):
    """Gemini embedding model client."""

    def __init__(self, api_key: str, model: str):
        self._client = google_genai.Client(api_key=api_key)
        self._model = model

    async def create(self, input_data) -> list[float]:
        text = input_data if isinstance(input_data, str) else str(input_data)
        result = await self._client.aio.models.embed_content(
            model=self._model, contents=text
        )
        return result.embeddings[0].values

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        results = []
        for text in input_data_list:
            result = await self._client.aio.models.embed_content(
                model=self._model, contents=text
            )
            results.append(result.embeddings[0].values)
        return results


class StubEmbedder(EmbedderClient):
    """Stub embedder — returns unit vectors. Used when no Gemini key is available."""

    def __init__(self, dim: int):
        self._unit: list[float] = [1.0 / (dim**0.5)] * dim

    async def create(self, input_data) -> list[float]:
        return self._unit

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        return [self._unit for _ in input_data_list]


class FallbackGeminiClient(GeminiClient):
    """GeminiClient that falls back to a secondary model on 503 UNAVAILABLE errors."""

    def __init__(self, primary_config: LLMConfig, fallback_config: LLMConfig):
        super().__init__(primary_config)
        self._fallback = GeminiClient(fallback_config)

    async def generate_response(
        self,
        messages: list[Message],
        response_model: type[BaseModel] | None = None,
        max_tokens: int | None = None,
        model_size: ModelSize = ModelSize.medium,
        group_id: str | None = None,
        prompt_name: str | None = None,
    ) -> dict:
        try:
            return await super().generate_response(
                messages, response_model, max_tokens, model_size, group_id, prompt_name
            )
        except Exception as e:
            err = str(e)
            if "503" in err or "UNAVAILABLE" in err:
                logger.warning(
                    f"Primary Gemini model unavailable ({self.model}), "
                    f"falling back to {self._fallback.model}"
                )
                return await self._fallback.generate_response(
                    messages,
                    response_model,
                    max_tokens,
                    model_size,
                    group_id,
                    prompt_name,
                )
            raise


class StubCrossEncoder(CrossEncoderClient):
    """Stub cross-encoder — returns equal scores. Replace with real reranker when ready."""

    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        return [(p, 1.0) for p in passages]


async def init_graphiti() -> Graphiti:
    global _graphiti
    if _graphiti is not None:
        return _graphiti

    if settings.gemini_api_key:
        llm_client = FallbackGeminiClient(
            primary_config=LLMConfig(
                api_key=settings.gemini_api_key,
                model=settings.graphiti_llm_model,
            ),
            fallback_config=LLMConfig(
                api_key=settings.gemini_api_key,
                model=settings.graphiti_llm_fallback_model,
            ),
        )
        embedder = GeminiEmbedder(
            api_key=settings.gemini_api_key,
            model=settings.graphiti_embed_model,
        )
    else:
        llm_client = GroqClient(
            LLMConfig(
                api_key=settings.groq_api_key,
                model=settings.llm_model.removeprefix("groq/"),
                max_tokens=settings.graphiti_groq_max_tokens,
            )
        )
        embedder = StubEmbedder(dim=settings.graphiti_embed_dim)

    _graphiti = Graphiti(
        settings.neo4j_uri,
        settings.neo4j_user,
        settings.neo4j_password,
        llm_client=llm_client,
        embedder=embedder,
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
