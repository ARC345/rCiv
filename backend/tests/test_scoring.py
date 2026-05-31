import asyncio
import pytest
from backend.scoring.confidence import (
    get_initial_confidence_for_claim,
    update_claim_confidence,
)


@pytest.mark.parametrize(
    "ctype,expected",
    [
        ("empirical", 0.3),
        ("methodological", 0.4),
        ("conceptual", 0.5),
        ("boundary", 0.4),
        ("unknown", 0.4),
    ],
)
def test_initial_confidence(ctype, expected):
    assert get_initial_confidence_for_claim(ctype) == pytest.approx(expected)


def test_update_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        asyncio.run(update_claim_confidence("claim-id", "supports", 1.0, "source-id"))
