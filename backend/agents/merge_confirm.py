import logging

from backend.agents.base import BaseAgent, LLMUnavailableError
from backend.config import settings

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You decide whether two scientific claims are INTERCHANGEABLE — whether merging
them into one canonical claim would lose any information.

Equivalent means: a careful reader learns nothing from claim A that they could
not learn from claim B, and vice versa. If either claim contains any information
absent from the other — a subject, a method or model name, a quantity, a metric,
a dataset, a condition, a qualifier — they are NOT equivalent.

Related is not equivalent. A claim about a mechanism is not equivalent to a
claim about the property it produces. A demonstration is not equivalent to a
definition. A summary is not equivalent to its specifics.

A wrong merge silently corrupts the knowledge graph; a missed merge is harmless
clutter. When uncertain, answer false.

Respond with valid JSON only, no prose, no markdown:
{"equivalent": true|false}
"""


class MergeConfirmAgent(BaseAgent):
    """Second-stage gate on `equivalent` stance verdicts, run on a stronger model.

    An unusable answer returns False — the conservative, no-merge side. An LLM outage
    raises LLMUnavailableError, so that the job runs again."""

    def __init__(self):
        super().__init__()
        self.model = settings.merge_confirm_model

    async def run(self, **kwargs) -> bool:
        claim_a = kwargs.get("claim_a", "")
        claim_b = kwargs.get("claim_b", "")
        source_a = kwargs.get("source_a")
        source_b = kwargs.get("source_b")
        lines = [f'Claim A: "{claim_a}"']
        if source_a:
            lines.append(f"Source of A: {source_a}")
        lines.append(f'Claim B: "{claim_b}"')
        if source_b:
            lines.append(f"Source of B: {source_b}")
        try:
            result = await self._call_llm_json(_SYSTEM_PROMPT, "\n".join(lines))
            return result.get("equivalent") is True
        except LLMUnavailableError:
            raise
        except Exception as e:
            logger.error("MergeConfirmAgent failed (defaulting to no-merge): %s", e)
            return False
