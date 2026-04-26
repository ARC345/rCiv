import logging
from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_STANCES = {"supports", "contradicts", "qualifies"}

_SYSTEM_PROMPT = """\
You extract scientific claims from research papers.

Each claim must satisfy ALL four AIDA constraints:
- Atomic: describes exactly one thought. Cannot be broken into smaller claims.
- Independent: makes sense without any surrounding context or prior knowledge of the paper.
- Declarative: a factual statement, not a question or instruction.
- Absolute: no hedging language. Never use: might, could, suggests, appears, seems, may.

Claim text must always be a neutral positive proposition — never negative or stance-dependent.
Wrong: "RNNs are inferior to transformers on translation tasks"
Right: "Transformers outperform RNNs on translation tasks"
The stance (how the paper relates to the proposition) is separate metadata, not part of the text.

For each claim also identify:
- type: the epistemic category
  - empirical: specific, measurable, timestamped ("Model X achieves Y% on benchmark Z")
  - methodological: technique claims ("Method A outperforms B on task C")
  - conceptual: foundational assertions ("Attention captures long-range dependencies")
  - boundary: applicability limits ("Technique X works on A but fails at B scale")
- stance: how this paper relates to the proposition
  - supports: the paper provides evidence for this claim
  - contradicts: the paper provides evidence against this claim
  - qualifies: the paper limits or refines this claim

Extract every verifiable claim the paper makes or challenges — primary findings,
ablation results, comparisons, architectural choices with stated justifications,
and boundary conditions. Do not extract background facts, well-known definitions,
or claims the paper merely cites from other work without evaluating.

Respond with valid JSON only — no markdown, no prose outside JSON:
{
  "claims": [
    {"text": "...", "type": "empirical|methodological|conceptual|boundary", "stance": "supports|contradicts|qualifies"},
    ...
  ]
}
"""


class ClaimExtractorAgent(BaseAgent):
    async def run(self, paper_id: str, **kwargs) -> list[dict]:
        title = kwargs.get("title", "")
        domain = kwargs.get("domain", "")
        body = kwargs.get("body", "")

        user_prompt = (
            f"Domain: {domain}\n"
            f"Title: {title}\n\n"
            f"{body}\n\n"
            "Extract all verifiable claims as a JSON object with a 'claims' array."
        )

        result = await self._call_llm_json(_SYSTEM_PROMPT, user_prompt)
        raw_claims = result.get("claims", [])

        claims = []
        for c in raw_claims:
            if not isinstance(c, dict):
                continue
            text = c.get("text", "").strip()
            claim_type = c.get("type", "")
            stance = c.get("stance", "")
            if not text:
                continue
            if claim_type not in _VALID_TYPES:
                logger.warning(
                    "Skipping claim with invalid type %r: %s", claim_type, text[:60]
                )
                continue
            if stance not in _VALID_STANCES:
                logger.warning(
                    "Skipping claim with invalid stance %r: %s", stance, text[:60]
                )
                continue
            claims.append({"text": text, "type": claim_type, "stance": stance})

        return claims
