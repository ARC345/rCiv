import logging
from backend.agents.base import BaseAgent, LLMUnavailableError

logger = logging.getLogger(__name__)

_VALID = {"equivalent", "supports", "contradicts", "unrelated"}

_SYSTEM_PROMPT = """\
You assess the logical relationship between two scientific claims, A and B.

Return JSON with one field "stance", one of:
- "equivalent": A and B are INTERCHANGEABLE — a careful reader learns nothing
  from A that they could not learn from B, and vice versa. If either claim
  contains any information absent from the other (a subject, a method or model
  name, a quantity, a dataset, a condition, a qualifier), they are NOT
  equivalent. If unsure between "equivalent" and "supports", answer "supports".
- "supports": distinct claims that corroborate or agree — including a mechanism
  and the property it produces, or a summary and its specifics.
- "contradicts": claims that make opposing assertions about the same thing.
- "unrelated": different topics.

Respond with valid JSON only, no prose, no markdown:
{"stance": "equivalent|supports|contradicts|unrelated"}
"""


class ClaimStanceAgent(BaseAgent):
    async def run(self, **kwargs) -> str:
        """Return one of equivalent|supports|contradicts|unrelated. An unusable answer gives 'unrelated'.
        An LLM outage raises LLMUnavailableError, so that the job runs again: a silent
        'unrelated' would disable dedup.

        Optional source_a/source_b (paper title — url) are included as judging context."""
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
            stance = result.get("stance", "unrelated")
            if stance not in _VALID:
                logger.warning("Invalid stance %r — defaulting to unrelated", stance)
                return "unrelated"
            return stance
        except LLMUnavailableError:
            raise
        except Exception as e:
            logger.error("ClaimStanceAgent failed: %s", e)
            return "unrelated"
