import logging
from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_VALID = {"equivalent", "supports", "contradicts", "unrelated"}

_SYSTEM_PROMPT = """\
You assess the logical relationship between two scientific claims, A and B.

Return JSON with one field "stance", one of:
- "equivalent": A and B assert the same thing (same quantity, same direction, same scope).
  Be strict — "improves X by 5%" and "improves X by 50%" are NOT equivalent.
- "supports": distinct claims that corroborate or agree.
- "contradicts": claims that make opposing assertions about the same thing.
- "unrelated": different topics.

Respond with valid JSON only, no prose, no markdown:
{"stance": "equivalent|supports|contradicts|unrelated"}
"""


class ClaimStanceAgent(BaseAgent):
    async def run(self, **kwargs) -> str:
        """Return one of equivalent|supports|contradicts|unrelated. Defaults to 'unrelated' on any failure."""
        claim_a = kwargs.get("claim_a", "")
        claim_b = kwargs.get("claim_b", "")
        try:
            result = await self._call_llm_json(
                _SYSTEM_PROMPT, f'Claim A: "{claim_a}"\nClaim B: "{claim_b}"'
            )
            stance = result.get("stance", "unrelated")
            if stance not in _VALID:
                logger.warning("Invalid stance %r — defaulting to unrelated", stance)
                return "unrelated"
            return stance
        except Exception as e:
            logger.error("ClaimStanceAgent failed: %s", e)
            return "unrelated"
