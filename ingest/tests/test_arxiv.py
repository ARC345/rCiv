from datetime import datetime, timezone

from ingest import arxiv as discovery


class _FakeAuthor:
    def __init__(self, name):
        self.name = name


class _FakeResult:
    def __init__(self, short_id, title="A Paper", abstract="The abstract."):
        self._short_id = short_id
        self.title = title
        self.summary = abstract
        self.authors = [_FakeAuthor("Alice"), _FakeAuthor("Bob")]
        self.published = datetime(2026, 6, 1, tzinfo=timezone.utc)

    def get_short_id(self):
        return self._short_id


class _FakeClient:
    def __init__(self, results):
        self._results = results
        self.searches = []

    def results(self, search):
        self.searches.append(search)
        return iter(self._results)


def test_discover_maps_metadata():
    fake = _FakeClient([_FakeResult("2406.01234v2")])
    papers = discovery.discover("cs.AI", 10, client=fake)
    assert len(papers) == 1
    p = papers[0]
    assert p["arxiv_id"] == "2406.01234"  # version stripped
    assert p["abs_url"] == "https://arxiv.org/abs/2406.01234"  # canonical, unversioned
    assert p["title"] == "A Paper"
    assert p["authors"] == ["Alice", "Bob"]
    assert p["abstract"] == "The abstract."
    assert p["date"] == "2026-06-01"


def test_discover_old_style_id_with_v_in_category():
    # 'v' inside the archive name (math.CV) must not be treated as a version marker
    fake = _FakeClient([_FakeResult("math.CV/0301234v1")])
    papers = discovery.discover("math.CV", 1, client=fake)
    assert papers[0]["arxiv_id"] == "math.CV/0301234"


def test_discover_builds_category_query():
    fake = _FakeClient([])
    discovery.discover("cs.AI", 7, client=fake)
    search = fake.searches[0]
    assert search.query == "cat:cs.AI"
    assert search.max_results == 7
