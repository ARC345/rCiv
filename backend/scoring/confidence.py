def get_initial_confidence_for_claim(claim_type: str) -> float:
    """Initial confidence by claim type. Empirical starts lower (needs evidence).
    TODO (beta): calibrate from real data; factor in api_keys.role trust tier."""
    return {
        "empirical": 0.3,
        "methodological": 0.4,
        "conceptual": 0.5,
        "boundary": 0.4,
    }.get(claim_type, 0.4)


async def update_claim_confidence(
    claim_id: str, stance: str, weight: float, source_id: str
) -> float:
    """Apply a stance verdict to a claim's confidence.

    Tag thresholds (reference): verified >= 0.85, preliminary 0.31-0.84, disputed <= 0.30.
    TODO (beta): source-diversity weighted model.
      - more independent sources -> higher confidence (corroboration)
      - same source again -> 0.5x weight (no self-corroboration)
      - aggregate: clamp((supports_w - contradicts_w + 1.0) / 2.0, 0, 1)
    The M1 merge path does NOT call this (it would crash) — reweighting hooks in here at beta.
    """
    raise NotImplementedError(
        "Confidence scoring not implemented — scheduled for beta. "
        "See docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md"
    )
