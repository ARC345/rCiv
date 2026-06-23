import pytest

from backend.scoring.confidence import (
    get_initial_confidence_for_claim,
    score_from_evidence,
    SourceRef,
    ReviewVerdict,
    derive_tags,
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


def _arxiv(i):
    return SourceRef(source_id=f"s{i}", source_type="arxiv")


def test_no_evidence_is_prior():
    assert score_from_evidence(0.3, [], 0, 0, []) == pytest.approx(0.3)
    assert score_from_evidence(0.5, [], 0, 0, []) == pytest.approx(0.5)


def test_worked_example():
    # empirical prior 0.3, kappa 4 -> a0=1.2, b0=2.8
    assert score_from_evidence(0.3, [_arxiv(1)], 0, 0, []) == pytest.approx(0.44)
    assert score_from_evidence(
        0.3, [_arxiv(1), _arxiv(2), _arxiv(3)], 0, 0, []
    ) == pytest.approx(0.60)
    assert score_from_evidence(
        0.3, [_arxiv(1), _arxiv(2), _arxiv(3)], 0, 1, []
    ) == pytest.approx(0.56)
    assert score_from_evidence(
        0.3, [_arxiv(1), _arxiv(2), _arxiv(3)], 0, 1, [ReviewVerdict("positive")]
    ) == pytest.approx(0.686, abs=1e-3)


def test_self_corroboration_discount():
    # same source_id twice: first full (1.0), second halved (0.5)
    one = score_from_evidence(0.3, [_arxiv(1)], 0, 0, [])
    dup = score_from_evidence(0.3, [_arxiv(1), SourceRef("s1", "arxiv")], 0, 0, [])
    two_indep = score_from_evidence(0.3, [_arxiv(1), _arxiv(2)], 0, 0, [])
    assert one < dup < two_indep


def test_authority_weighting():
    arxiv = score_from_evidence(0.3, [SourceRef("a", "arxiv")], 0, 0, [])
    agent = score_from_evidence(0.3, [SourceRef("a", "agent")], 0, 0, [])
    unknown = score_from_evidence(0.3, [SourceRef("a", "mystery")], 0, 0, [])
    assert arxiv > agent
    assert agent == pytest.approx(unknown)  # unknown falls back to 0.4 == agent


def test_contradiction_lowers():
    base = score_from_evidence(0.3, [_arxiv(1)], 0, 0, [])
    contra = score_from_evidence(0.3, [_arxiv(1)], 0, 1, [])
    assert contra < base


def test_bounded_and_diminishing():
    sources = [_arxiv(i) for i in range(50)]
    score = score_from_evidence(0.3, sources, 0, 0, [])
    assert 0.0 <= score < 1.0
    # diminishing returns: 5th source adds less than the 2nd
    s1 = score_from_evidence(0.3, [_arxiv(i) for i in range(1)], 0, 0, [])
    s2 = score_from_evidence(0.3, [_arxiv(i) for i in range(2)], 0, 0, [])
    s4 = score_from_evidence(0.3, [_arxiv(i) for i in range(4)], 0, 0, [])
    s5 = score_from_evidence(0.3, [_arxiv(i) for i in range(5)], 0, 0, [])
    assert (s2 - s1) > (s5 - s4)


def test_negative_review_lowers():
    base = score_from_evidence(0.5, [_arxiv(1)], 0, 0, [])
    neg = score_from_evidence(0.5, [_arxiv(1)], 0, 0, [ReviewVerdict("negative")])
    assert neg < base


def test_tag_bands():
    assert "verified" in derive_tags(0.85, False, [])
    assert "verified" in derive_tags(0.99, False, [])
    assert "preliminary" in derive_tags(0.84, False, [])
    assert "preliminary" in derive_tags(0.31, False, [])
    assert "disputed" in derive_tags(0.30, False, [])
    assert "disputed" in derive_tags(0.05, False, [])


def test_exactly_one_band():
    bands = {"verified", "preliminary", "disputed"}
    for score in (0.1, 0.5, 0.9):
        out = set(derive_tags(score, False, []))
        assert len(out & bands) == 1


def test_conflicting_independent_of_band():
    out = derive_tags(0.9, True, [])
    assert "verified" in out and "conflicting" in out


def test_preserves_orthogonal_tags_and_recomputes():
    # constitutional/legacy preserved; stale band + stale conflicting replaced
    out = derive_tags(0.9, False, ["constitutional", "preliminary", "conflicting"])
    assert "constitutional" in out
    assert "verified" in out
    assert "preliminary" not in out
    assert "conflicting" not in out  # no contradicts now -> dropped
