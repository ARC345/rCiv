import httpx
import pytest

from ingest import seed


class _FakeClient:
    """In-memory PlatformClient double."""

    def __init__(self, seeded_urls=frozenset(), submit_ok=True, healthy=True):
        self.seeded_urls = set(seeded_urls)
        self.submit_ok = submit_ok
        self.healthy = healthy
        self.submitted = []

    async def health(self):
        return self.healthy

    async def source_already_seeded(self, url):
        return url in self.seeded_urls

    async def submit_claim(self, **kwargs):
        self.submitted.append(kwargs)
        return self.submit_ok

    async def aclose(self):
        pass


PAPERS = [
    {
        "arxiv_id": "2406.00001",
        "title": "Paper One",
        "authors": ["A"],
        "abstract": "Abstract one.",
        "abs_url": "https://arxiv.org/abs/2406.00001",
        "date": "2026-06-01",
    },
    {
        "arxiv_id": "2406.00002",
        "title": "Paper Two",
        "authors": ["B"],
        "abstract": "Abstract two.",
        "abs_url": "https://arxiv.org/abs/2406.00002",
        "date": "2026-06-02",
    },
]


def _patch_pipeline(monkeypatch, sections, claims_per_chunk):
    monkeypatch.setattr(seed.discovery, "discover", lambda d, c, client=None: PAPERS)

    async def fake_fetch(http, arxiv_id):
        return sections

    monkeypatch.setattr(seed.body, "fetch_sections", fake_fetch)

    async def fake_extract(text, title, model=None):
        return list(claims_per_chunk)

    monkeypatch.setattr(seed.extract, "extract_claims", fake_extract)


async def test_seed_submits_claims_and_counts(monkeypatch):
    _patch_pipeline(
        monkeypatch,
        sections=[{"section_title": "S1", "text": "body"}],
        claims_per_chunk=[{"text": "c", "claim_type": "empirical"}],
    )
    fake = _FakeClient()
    summary = await seed.run("cs.AI", 2, client=fake, http=httpx.AsyncClient())
    # 2 papers × 2 chunks (abstract + S1) × 1 claim
    assert summary.claims_submitted == 4
    assert summary.papers_seeded == 2
    assert summary.papers_skipped == 0
    assert len(fake.submitted) == 4
    assert fake.submitted[0]["source_url"] == PAPERS[0]["abs_url"]
    assert fake.submitted[0]["source_title"] == "Paper One"


async def test_seed_skips_already_seeded(monkeypatch):
    _patch_pipeline(
        monkeypatch,
        sections=None,
        claims_per_chunk=[{"text": "c", "claim_type": "empirical"}],
    )
    fake = _FakeClient(seeded_urls={PAPERS[0]["abs_url"]})
    summary = await seed.run("cs.AI", 2, client=fake, http=httpx.AsyncClient())
    assert summary.papers_skipped == 1
    assert summary.papers_seeded == 1
    assert all(s["source_url"] == PAPERS[1]["abs_url"] for s in fake.submitted)


async def test_seed_abstract_only_fallback_counted(monkeypatch):
    _patch_pipeline(
        monkeypatch,
        sections=None,  # ar5iv fetch failed
        claims_per_chunk=[{"text": "c", "claim_type": "boundary"}],
    )
    fake = _FakeClient()
    summary = await seed.run("cs.AI", 2, client=fake, http=httpx.AsyncClient())
    assert summary.papers_abstract_only == 2
    assert summary.claims_submitted == 2  # one chunk (abstract) per paper


async def test_seed_submit_failures_counted_run_continues(monkeypatch):
    _patch_pipeline(
        monkeypatch,
        sections=None,
        claims_per_chunk=[{"text": "c", "claim_type": "empirical"}],
    )
    fake = _FakeClient(submit_ok=False)
    summary = await seed.run("cs.AI", 2, client=fake, http=httpx.AsyncClient())
    assert summary.claims_failed == 2
    assert summary.claims_submitted == 0
    assert summary.papers_failed == 2


async def test_seed_aborts_when_api_down(monkeypatch):
    _patch_pipeline(monkeypatch, sections=None, claims_per_chunk=[])
    fake = _FakeClient(healthy=False)
    with pytest.raises(SystemExit):
        await seed.run("cs.AI", 1, client=fake, http=httpx.AsyncClient())
