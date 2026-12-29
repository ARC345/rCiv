"""Claim extractor — calls LiteLLM directly (producer-side; never imports backend.*)."""

import json
import logging

from litellm import acompletion

from ingest.config import LLM_MODEL, OMNIROUTE_API_KEY, OMNIROUTE_URL

logger = logging.getLogger(__name__)


def _llm_target(model: str) -> dict:
    """Send "omniroute/<model>" to the gateway. The platform has the same rule; this
    tool must not import backend.*."""
    prefix, _, name = model.partition("/")
    if prefix != "omniroute":
        return {"model": model}
    return {
        "model": f"openai/{name}",
        "api_base": OMNIROUTE_URL.rstrip("/") + "/v1",
        "api_key": OMNIROUTE_API_KEY,
    }


VALID_CLAIM_TYPES = {"empirical", "methodological", "conceptual", "boundary"}

SYSTEM_PROMPT = """\
You extract atomic, falsifiable claims from research-paper text.

A claim is one self-contained assertion that could in principle be supported or
contradicted by evidence. Include enough context (model, dataset, condition)
for the claim to stand alone without the paper.

Assign each claim exactly one claim_type:
- empirical: a measured or observed result ("X achieves 41.0 BLEU on WMT14 EN-FR")
- methodological: about a method or approach ("we apply low-rank decomposition to weight updates")
- conceptual: a definition, framework, or idea ("attention is a content-based addressing mechanism")
- boundary: a limitation or scope condition ("only effective at 100B+ parameter scale")

Rules:
- Skip background or related-work statements about OTHER papers' results.
- Skip vague self-promotion ("our method is novel and effective").
- Output STRICT JSON only — an array: [{"text": "...", "claim_type": "..."}]
- Output [] if the text contains no extractable claims."""


def _parse_claims(content: str) -> list[dict] | None:
    """Parse + validate an LLM response.

    Returns None when the payload is unparseable (retryable); otherwise the
    valid claims, with malformed entries dropped (not retryable).
    """
    content = content.strip()
    if "<think>" in content:
        content = content.split("</think>", 1)[-1].strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        raw = json.loads(content)
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, list):
        return None
    claims = []
    for entry in raw:
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("text"), str)
            and entry["text"].strip()
            and entry.get("claim_type") in VALID_CLAIM_TYPES
        ):
            claims.append(
                {"text": entry["text"].strip(), "claim_type": entry["claim_type"]}
            )
        else:
            logger.warning("Dropping malformed claim entry: %r", entry)
    return claims


async def extract_claims(
    chunk_text: str, paper_title: str, model: str = LLM_MODEL
) -> list[dict]:
    """Extract claims from one chunk. Retries once on LLM/parse failure, then
    returns [] — a bad chunk never aborts the paper (spec error-handling table)."""
    user_prompt = f"Paper: {paper_title}\n\nText:\n{chunk_text}"
    for attempt in (1, 2):
        try:
            response = await acompletion(
                **_llm_target(model),
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0,
            )
            claims = _parse_claims(response.choices[0].message.content or "")
            if claims is not None:
                return claims
            logger.warning("Unparseable extraction response (attempt %d)", attempt)
        except Exception as e:
            logger.warning("Extraction LLM call failed (attempt %d): %s", attempt, e)
    return []
