from dataclasses import dataclass
from typing import Literal

from backend.constants import (
    CONF_PRIOR_STRENGTH,
    CONF_W_AUTHORITY,
    CONF_W_AUTHORITY_DEFAULT,
    CONF_W_SUPPORT,
    CONF_W_CONTRADICT,
    CONF_W_REVIEW,
    VERIFIED_THRESHOLD,
    DISPUTED_THRESHOLD,
)


def get_initial_confidence_for_claim(claim_type: str) -> float:
    """Initial confidence by claim type. Empirical starts lower (needs evidence).
    TODO (beta): calibrate from real data; factor in api_keys.role trust tier."""
    return {
        "empirical": 0.3,
        "methodological": 0.4,
        "conceptual": 0.5,
        "boundary": 0.4,
    }.get(claim_type, 0.4)


@dataclass(frozen=True)
class SourceRef:
    """One source backing a claim. `source_id` is the self-corroboration dedup key;
    `source_type` drives the authority weight."""

    source_id: str
    source_type: str


@dataclass(frozen=True)
class ReviewVerdict:
    """A reviewer agent's verdict (M4 slot). Empty list until M4 wires it in."""

    polarity: Literal["positive", "negative"]


def score_from_evidence(
    prior: float,
    direct_sources: list[SourceRef],
    supporting: int,
    contradicting: int,
    reviews: list[ReviewVerdict],
) -> float:
    """Posterior mean of a Beta distribution seeded by the type prior and updated
    with weighted pseudo-counts. Pure, no I/O. Returns confidence in [0, 1]."""
    alpha = prior * CONF_PRIOR_STRENGTH
    beta = (1.0 - prior) * CONF_PRIOR_STRENGTH

    seen: set[str] = set()
    for s in direct_sources:
        w = CONF_W_AUTHORITY.get(s.source_type, CONF_W_AUTHORITY_DEFAULT)
        if s.source_id in seen:
            w *= 0.5  # repeat of the same source — no full self-corroboration
        else:
            seen.add(s.source_id)
        alpha += w

    alpha += supporting * CONF_W_SUPPORT
    beta += contradicting * CONF_W_CONTRADICT

    for r in reviews:
        if r.polarity == "positive":
            alpha += CONF_W_REVIEW
        else:
            beta += CONF_W_REVIEW

    assert alpha + beta > 0  # κ > 0 guarantees this
    return alpha / (alpha + beta)


_SCORE_BANDS = ("verified", "preliminary", "disputed")


def derive_tags(
    score: float, has_contradicts: bool, existing_tags: list[str]
) -> list[str]:
    """Recompute the score-band tag and the conflicting flag, preserving all other
    tags (e.g. constitutional, legacy). Owns exactly two slots."""
    tags = [t for t in existing_tags if t not in _SCORE_BANDS and t != "conflicting"]
    if score >= VERIFIED_THRESHOLD:
        tags.append("verified")
    elif score <= DISPUTED_THRESHOLD:
        tags.append("disputed")
    else:
        tags.append("preliminary")
    if has_contradicts:
        tags.append("conflicting")
    return tags
