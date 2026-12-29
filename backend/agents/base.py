import json
import logging
import os
from abc import ABC, abstractmethod

from litellm import acompletion

from backend.config import settings
from backend.constants import LLM_RETRIES, LLM_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


def export_llm_keys() -> None:
    """LiteLLM reads provider keys from the environment, not from our settings."""
    for name in ("groq_api_key", "gemini_api_key", "deepseek_api_key"):
        if value := getattr(settings, name):
            os.environ.setdefault(name.upper(), value)


def llm_target(model: str) -> dict:
    """LiteLLM arguments that select the model. The OmniRoute gateway has an
    OpenAI-compatible API; LiteLLM knows all other providers itself."""
    prefix, _, name = model.partition("/")
    if prefix != "omniroute":
        return {"model": model}
    return {
        "model": f"openai/{name}",
        "api_base": settings.omniroute_url.rstrip("/") + "/v1",
        "api_key": settings.omniroute_api_key,
    }


class AgentError(Exception):
    pass


class LLMUnavailableError(AgentError):
    """The LLM call itself failed. The caller must retry later, not guess a verdict."""


class BaseAgent(ABC):
    def __init__(self):
        self.model = settings.llm_model
        export_llm_keys()

    async def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        try:
            response = await acompletion(
                **llm_target(self.model),
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0,
                timeout=LLM_TIMEOUT_SECONDS,
                num_retries=LLM_RETRIES,
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            raise LLMUnavailableError(f"LLM call failed: {e}") from e

    async def _call_llm_json(self, system_prompt: str, user_prompt: str) -> dict:
        content = await self._call_llm(system_prompt, user_prompt)
        content = content.strip()
        # Strip reasoning model <think>...</think> blocks
        if "<think>" in content:
            content = content.split("</think>", 1)[-1].strip()
        # Strip markdown code fences if present
        if content.startswith("```"):
            content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            logger.error(f"LLM returned invalid JSON: {content!r}")
            raise AgentError(f"LLM returned invalid JSON: {e}") from e

    @abstractmethod
    async def run(self, **kwargs) -> dict:
        pass
