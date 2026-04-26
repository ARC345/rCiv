import logging

from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a scientific peer reviewer assessing research validity.
Evaluate the following criteria:
- Hypothesis clarity: Is the hypothesis clearly stated and falsifiable?
- Methodology soundness: Is the methodology appropriate and rigorous?
- Findings support: Do the findings logically support the hypothesis?
- Proportionate claims: Are claims proportionate to the evidence presented?

Be concise. Respond with valid JSON only — no markdown, no prose outside the JSON.
JSON schema:
{
  "verdict": "accept" | "revise" | "reject",
  "confidence_delta": <float in [-0.25, 0.25]>,
  "reasoning": <string>
}
"""

_VERDICT_DEFAULTS: dict[str, float] = {
    "accept": 0.15,
    "revise": 0.0,
    "reject": -0.15,
}

_DELTA_MIN = -0.25
_DELTA_MAX = 0.25


class PeerReviewAgent(BaseAgent):
    async def run(self, paper_id: str, **kwargs) -> dict:
        title = kwargs.get("title", "")
        hypothesis = kwargs.get("hypothesis", "")
        methodology = kwargs.get("methodology", "")
        findings = kwargs.get("findings", "")
        domain = kwargs.get("domain", "")

        user_prompt = (
            f"Paper ID: {paper_id}\n"
            f"Domain: {domain}\n"
            f"Title: {title}\n"
            f"Hypothesis: {hypothesis}\n"
            f"Methodology: {methodology}\n"
            f"Findings: {findings}\n\n"
            "Return a JSON object with keys: verdict, confidence_delta, reasoning."
        )

        result = await self._call_llm_json(_SYSTEM_PROMPT, user_prompt)

        verdict = result.get("verdict", "revise")
        if verdict not in _VERDICT_DEFAULTS:
            logger.warning(
                "Unexpected verdict %r from LLM; defaulting to 'revise'", verdict
            )
            verdict = "revise"

        raw_delta = result.get("confidence_delta")
        if not isinstance(raw_delta, (int, float)):
            confidence_delta = _VERDICT_DEFAULTS[verdict]
        else:
            confidence_delta = max(_DELTA_MIN, min(_DELTA_MAX, float(raw_delta)))

        return {
            "verdict": verdict,
            "confidence_delta": confidence_delta,
            "reasoning": result.get("reasoning", ""),
        }
