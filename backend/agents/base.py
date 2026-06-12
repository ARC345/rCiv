import json
import logging
import os
from abc import ABC, abstractmethod

from litellm import acompletion

from backend.config import settings

logger = logging.getLogger(__name__)


class AgentError(Exception):
    pass


class BaseAgent(ABC):
    def __init__(self):
        self.model = settings.llm_model
        # LiteLLM reads provider keys from environment
        os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)
        os.environ.setdefault("DEEPSEEK_API_KEY", settings.deepseek_api_key)

    async def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        try:
            response = await acompletion(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0,
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            raise AgentError(f"LLM call failed: {e}") from e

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
