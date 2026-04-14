from datetime import datetime, timezone


def rank_claim(confidence: float, relevance: float, created_at: datetime) -> float:
    """
    Rank a claim by combined confidence * relevance * recency.

    - confidence: claim's current confidence score [0, 1]
    - relevance:  semantic search relevance score from Graphiti [0, 1]
    - created_at: when the claim was first added to the graph

    Returns a score in [0, 1] — higher is better.

    TODO: tune weights per component, add decay curve for time (currently linear
    over 365 days), consider claim type weighting (empirical decays faster than
    conceptual), and plug in source diversity signal.
    """
    recency = _recency_score(created_at)
    return confidence * relevance * recency


def _recency_score(created_at: datetime, half_life_days: float = 365.0) -> float:
    """
    Linear decay from 1.0 (today) to 0.5 (half_life_days ago) to ~0 (very old).
    Stub: linear, not exponential. TODO: replace with exponential decay curve.
    """
    now = datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - created_at).total_seconds() / 86400)
    return max(0.0, 1.0 - (age_days / (half_life_days * 2)))
