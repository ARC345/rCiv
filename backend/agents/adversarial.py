import logging

from backend.agents.base import AgentError, BaseAgent

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are a rigorous scientific adversary. Your job is to stress-test research by finding "
    "weaknesses, alternative explanations, methodological flaws, and unsubstantiated claims. "
    "Be specific and constructive. "
    "Respond with valid JSON only — no markdown, no prose outside the JSON. "
    "JSON schema: "
    '{"challenges": [<string>, ...], "confidence_delta": <float in [-0.2, 0.05]>, "reasoning": <string>}'
)

_DELTA_MIN = -0.2
_DELTA_MAX = 0.05
_DELTA_DEFAULT = -0.05


class AdversarialAgent(BaseAgent):
    async def run(self, paper_id: str, **kwargs) -> dict:
        title = kwargs.get("title", "")
        hypothesis = kwargs.get("hypothesis", "")
        methodology = kwargs.get("methodology", "")
        findings = kwargs.get("findings", "")
        domain = kwargs.get("domain", "")

        user_prompt = (
            f"Paper ID: {paper_id}\n"
            f"Title: {title}\n"
            f"Domain: {domain}\n"
            f"Hypothesis: {hypothesis}\n"
            f"Methodology: {methodology}\n"
            f"Findings: {findings}\n\n"
            "Critically evaluate this research. Return a JSON object with keys: "
            "challenges (list of strings), confidence_delta (float), reasoning (string)."
        )

        try:
            result = await self._call_llm_json(_SYSTEM_PROMPT, user_prompt)
        except AgentError as exc:
            logger.warning("AdversarialAgent error for paper %s: %s", paper_id, exc)
            return {
                "challenges": [],
                "confidence_delta": _DELTA_DEFAULT,
                "reasoning": "Unable to complete adversarial analysis.",
            }

        challenges = result.get("challenges", [])
        if not isinstance(challenges, list):
            challenges = [str(challenges)]

        try:
            delta = float(result.get("confidence_delta", _DELTA_DEFAULT))
        except (TypeError, ValueError):
            delta = _DELTA_DEFAULT
        delta = max(_DELTA_MIN, min(_DELTA_MAX, delta))

        return {
            "challenges": challenges,
            "confidence_delta": delta,
            "reasoning": result.get("reasoning", ""),
        }
