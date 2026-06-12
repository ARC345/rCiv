from pathlib import Path

import httpx

from ingest import body

FIXTURE = Path(__file__).parent / "fixtures" / "ar5iv_sample.html"


def test_parse_sections_titles_and_text():
    sections = body.parse_sections(FIXTURE.read_text())
    titles = [s["section_title"] for s in sections]
    assert titles == ["1 Introduction", "2 Results"]
    assert "quadratically" in sections[0]["text"]
    assert "28.4 BLEU" in sections[1]["text"]


def test_parse_sections_includes_nested_subsection_text_in_parent():
    sections = body.parse_sections(FIXTURE.read_text())
    assert "parallelization" in sections[0]["text"]


def test_parse_sections_strips_noncontent():
    sections = body.parse_sections(FIXTURE.read_text())
    all_text = "\n".join(s["text"] for s in sections)
    assert "Vaswani" not in all_text  # bibliography
    assert "Figure 1" not in all_text  # figure caption
    assert "tabular junk" not in all_text  # table
    assert "navigation chrome" not in all_text


def test_parse_sections_empty_html():
    assert body.parse_sections("<html><body></body></html>") == []


async def test_fetch_sections_http_error_returns_none():
    transport = httpx.MockTransport(lambda req: httpx.Response(404))
    async with httpx.AsyncClient(transport=transport) as http:
        assert await body.fetch_sections(http, "9999.99999") is None


async def test_fetch_sections_ok():
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text=FIXTURE.read_text())
    )
    async with httpx.AsyncClient(transport=transport) as http:
        sections = await body.fetch_sections(http, "1706.03762")
    assert sections is not None and len(sections) == 2
