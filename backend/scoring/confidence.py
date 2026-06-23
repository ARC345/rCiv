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
from backend.db.claims_graph import count_stance_edges
from backend.errors import ResolveInfraError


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


async def recompute_claim_confidence(claim_id: str, pool, graphiti) -> float:
    """Derive confidence + tags for one claim from its current evidence and persist them
    in a single UPDATE. Idempotent. Raises ResolveInfraError if the graph read fails."""
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT claim_type, tags, graphiti_node_uuid FROM claims WHERE id=%s",
                (claim_id,),
            )
        ).fetchone()
        if row is None:
            raise ValueError(f"recompute: claim {claim_id} not found")
        claim_type, tags, node_uuid = row[0], list(row[1]), row[2]

        src_rows = await (
            await conn.execute(
                "SELECT s.id, s.source_type FROM claim_sources cs "
                "JOIN sources s ON s.id = cs.source_id WHERE cs.claim_id=%s",
                (claim_id,),
            )
        ).fetchall()

        sources = [SourceRef(str(r[0]), r[1]) for r in src_rows]

        try:
            supporting, contradicting = (0, 0)
            if node_uuid:
                supporting, contradicting = await count_stance_edges(
                    graphiti, node_uuid
                )
        except Exception as e:
            raise ResolveInfraError(
                f"recompute: graph unavailable for {claim_id}: {e}"
            ) from e

        prior = get_initial_confidence_for_claim(claim_type)
        score = score_from_evidence(
            prior, sources, supporting, contradicting, reviews=[]
        )
        new_tags = derive_tags(score, contradicting > 0, tags)

        await conn.execute(
            "UPDATE claims SET confidence=%s, tags=%s, updated_at=NOW() WHERE id=%s",
            (score, new_tags, claim_id),
        )
        await conn.commit()
    return score
