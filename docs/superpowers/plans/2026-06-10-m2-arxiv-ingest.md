# M2 arXiv Full-Body Ingest Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Seed the knowledge graph with claims extracted from full arXiv paper bodies via a producer-side `ingest/` package that talks to the Platform only over the public HTTP API.

**Architecture:** A standalone ingest pipeline (discovery → idempotency check → ar5iv body fetch → section chunking → LLM extraction → `POST /claims`) acting as a degenerate single-agent Lab. The Platform gains only two small additions: a server-derived `[arxiv-seed]` tag and `GET /sources?url=` for idempotency. All dedup happens in the existing resolve worker — the seed deliberately submits duplicates.

**Tech Stack:** Python 3.12, httpx (async + MockTransport in tests), BeautifulSoup4, `arxiv` package (Atom API), LiteLLM → DeepSeek (`deepseek/deepseek-chat`), pytest with `asyncio_mode = auto`.

**Spec:** `docs/superpowers/specs/2026-06-01-m2-arxiv-extraction-design.md`
**Milestone:** `planning/milestones/M2-arxiv-extraction.md`

**Conventions that apply to every task:**
- Run everything through pixi: `pixi run test`, never bare `pytest`. To run a subset: `pixi run pytest <path> -v` works because pixi exposes the env (use `pixi run python -m pytest <path> -v` if a bare `pytest` task arg fails).
- `pytest.ini` sets `asyncio_mode = auto` — async test functions need no decorators.
- `ingest/` MUST NOT import `backend.*` (producer/platform boundary). `ingest/` reads config from env via `python-dotenv`.
- Commit after every green test cycle, conventional-commit style with `(M2)` scope, e.g. `feat(M2): ...`.

## File structure

```
ingest/                      # NEW — producer-side seed tool (no backend imports)
  __init__.py
  config.py                  # env-driven settings (API base, LLM model, token budget)
  arxiv.py                   # discovery via arXiv Atom API (arxiv package)
  body.py                    # ar5iv HTML fetch + section-aware parse
  chunk.py                   # sections → chunks under token budget
  extract.py                 # LiteLLM claim extraction (+ prompt, validation)
  client.py                  # PlatformClient — /health, /sources?url=, POST /claims
  seed.py                    # orchestrator + CLI (--domain, --count)
  tests/
    __init__.py
    test_extract.py
    test_body.py
    test_chunk.py
    test_arxiv.py
    test_client.py
    test_seed.py
    fixtures/
      ar5iv_sample.html
backend/api/sources.py       # MODIFY — add GET /sources?url=
backend/api/claims.py        # MODIFY — server-side [arxiv-seed] tag
backend/tests/test_api.py    # MODIFY — tests for both platform changes
pixi.toml                    # MODIFY — seed + test tasks
.env.example                 # MODIFY — DEEPSEEK_API_KEY, INGEST_LLM_MODEL
CLAUDE.md                    # MODIFY — document ingest/ + seed command
scripts/seed_arxiv.py        # DELETE (dead paper-centric code)
scripts/compare_claims.py    # DELETE (queries removed papers table)
scripts/tests/               # DELETE (tests of deleted script)
scripts/ingest_papers.py     # DELETE (untracked dead stub)
```

---

## Chunk 1: Platform-side changes + dead-code cleanup

### Task 1: `GET /sources?url=` lookup endpoint

**Files:**
- Modify: `backend/api/sources.py`
- Test: `backend/tests/test_api.py` (append)

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/test_api.py`:

```python
async def test_source_lookup_by_url():
    url = "https://arxiv.org/abs/m2-lookup-1"
    async with client() as c:
        r = await c.post("/claims", json={**BASE, "source_url": url})
        assert r.status_code == 201
        r = await c.get("/sources", params={"url": url})
    assert r.status_code == 200
    d = r.json()
    assert d["url"] == url
    assert d["source_type"] == "arxiv"
    assert d["claim_count"] == 1


async def test_source_lookup_unknown_url_404():
    async with client() as c:
        r = await c.get("/sources", params={"url": "https://arxiv.org/abs/m2-nope"})
    assert r.status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest backend/tests/test_api.py -k source_lookup -v`
Expected: FAIL — both tests get 405 or 404 from FastAPI (no `GET /sources` route yet). (If DB is down they skip — start it with `docker compose up -d` first.)

- [ ] **Step 3: Implement the lookup route**

In `backend/api/sources.py`: extract the shared row→model mapping and add the query route. Replace the whole file body below the `SourceResponse` model with:

```python
_SOURCE_SELECT = """
    SELECT s.id, s.url, s.source_type, s.title, s.created_at,
           (SELECT COUNT(*) FROM claim_sources cs WHERE cs.source_id = s.id) AS claim_count
    FROM sources s
"""


def _row_to_source(row) -> SourceResponse:
    return SourceResponse(
        id=str(row[0]),
        url=row[1],
        source_type=row[2],
        title=row[3],
        created_at=row[4].isoformat(),
        claim_count=int(row[5]),
    )


@router.get("", response_model=SourceResponse)
async def lookup_source(url: str = Query(..., min_length=1)):
    """Look up a source by exact URL — used by the M2 ingester for idempotency."""
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(_SOURCE_SELECT + " WHERE s.url = %s", (url,))
            ).fetchone()
    except Exception as e:
        logger.error("lookup_source %s failed: %s", url, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return _row_to_source(row)


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(source_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            row = await (
                await conn.execute(_SOURCE_SELECT + " WHERE s.id = %s", (source_id,))
            ).fetchone()
    except Exception as e:
        logger.error("get_source %s failed: %s", source_id, e)
        raise HTTPException(500, "Failed to fetch source")
    if row is None:
        raise HTTPException(404, "Source not found")
    return _row_to_source(row)
```

Also add `Query` to the fastapi import: `from fastapi import APIRouter, HTTPException, Query`.

Both routes coexist in the final file — `GET "/sources"` (query param) and `GET "/sources/{source_id}"` are distinct paths; FastAPI matches the exact path first. Do not delete the existing `get_source` route; the snippet above is the complete new file body below the `SourceResponse` model.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest backend/tests/test_api.py -k "source" -v`
Expected: PASS (new tests plus all pre-existing source tests still green).

- [ ] **Step 5: Commit**

```bash
git add backend/api/sources.py backend/tests/test_api.py
git commit -m "feat(M2): GET /sources?url= — exact-URL lookup for ingest idempotency"
```

### Task 2: Server-derived `[arxiv-seed]` tag

**Files:**
- Modify: `backend/api/claims.py:88` (the `tags = ...` line in `submit_claim`)
- Test: `backend/tests/test_api.py` (append)

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/test_api.py`:

```python
async def test_arxiv_source_gets_arxiv_seed_tag():
    async with client() as c:
        r = await c.post(
            "/claims", json={**BASE, "source_url": "https://arxiv.org/abs/m2-tag-1"}
        )
    assert r.status_code == 201
    assert "arxiv-seed" in r.json()["tags"]


async def test_non_arxiv_source_no_arxiv_seed_tag():
    async with client() as c:
        r = await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://example.com/m2-tag-2",
                "source_type": "url",
            },
        )
    assert r.status_code == 201
    assert "arxiv-seed" not in r.json()["tags"]


async def test_claims_filter_by_arxiv_seed_tag():
    async with client() as c:
        await c.post(
            "/claims",
            json={
                **BASE,
                "source_url": "https://arxiv.org/abs/m2-tag-3",
                "text": "Tag filter probe claim M2",
            },
        )
        r = await c.get("/claims", params={"tag": "arxiv-seed"})
    assert r.status_code == 200
    assert any("arxiv-seed" in i["tags"] for i in r.json()["items"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest backend/tests/test_api.py -k arxiv_seed -v`
Expected: FAIL — `"arxiv-seed" in tags` assertions fail (tag not derived yet).

- [ ] **Step 3: Implement tag derivation**

In `backend/api/claims.py`, `submit_claim`, change:

```python
    tags = ["preliminary"] + (["constitutional"] if claim.constitutional else [])
```

to:

```python
    tags = ["preliminary"] + (["constitutional"] if claim.constitutional else [])
    if claim.source_type == "arxiv":
        tags.append("arxiv-seed")  # authoritative, server-derived (M2 seed queryability)
```

(i.e. keep the existing `tags = ...` line unchanged and insert the two-line `if` block immediately after it.)

- [ ] **Step 4: Run the full backend suite — pre-existing tests use `source_type: "arxiv"` and may assert exact tag lists**

Run: `pixi run python -m pytest backend/tests -v`
Expected: new tests PASS. If any pre-existing test asserts tag-list equality (e.g. `tags == ["preliminary"]`) it will now fail — update those assertions to membership checks (`"preliminary" in tags`), since `arxiv-seed` is now expected for arxiv-sourced claims. Do not weaken non-tag assertions.

- [ ] **Step 5: Commit**

```bash
git add backend/api/claims.py backend/tests/test_api.py
git commit -m "feat(M2): server-derived arxiv-seed tag on arxiv-sourced claims"
```

### Task 3: Delete dead paper-centric scripts

**Files:**
- Delete: `scripts/seed_arxiv.py`, `scripts/compare_claims.py`, `scripts/tests/` (whole dir), `scripts/ingest_papers.py` (untracked)
- Modify: `pixi.toml` (remove the now-broken `seed` task line; re-added in Task 11)

- [ ] **Step 1: Verify nothing live imports the dead scripts**

Run: `grep -rn "seed_arxiv\|compare_claims\|ingest_papers" --include="*.py" --include="*.toml" --include="*.md" backend/ scripts/ pixi.toml CLAUDE.md | grep -v scripts/tests`
Expected: only the `pixi.toml` `seed` task line and self-references inside the dead files themselves. (`scripts/seed_arxiv.py` imports `backend.worker.enqueue` and the removed `papers` table; `compare_claims.py` imports the deleted `ClaimExtractorAgent` — both are M1-era dead code per spec.)

- [ ] **Step 2: Delete**

```bash
git rm scripts/seed_arxiv.py scripts/compare_claims.py
git rm -r scripts/tests
rm scripts/ingest_papers.py
```

In `pixi.toml`, delete the line:

```toml
seed = "PYTHONPATH=. python scripts/seed_arxiv.py"
```

- [ ] **Step 3: Verify the suite still passes and nothing references the deleted files**

Run: `pixi run test && pixi run lint`
Expected: PASS, no import errors.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "chore(M2): remove dead paper-centric scripts (seed_arxiv, compare_claims, ingest_papers)"
```

---

## Chunk 2: Ingest core — extractor, body parser, chunker

### Task 4: `ingest/` scaffold + config

**Files:**
- Create: `ingest/__init__.py`, `ingest/tests/__init__.py`, `ingest/config.py`
- Modify: `.env.example`

- [ ] **Step 1: Create the package**

```bash
mkdir -p ingest/tests/fixtures
touch ingest/__init__.py ingest/tests/__init__.py
```

- [ ] **Step 2: Write `ingest/config.py`**

```python
"""Ingest-side configuration.

The ingester is a Platform *client* (a degenerate single-agent Lab) — it must
never import backend.*; all settings come from the environment / .env.
"""
import os

from dotenv import load_dotenv

load_dotenv()

API_BASE = os.getenv("INGEST_API_BASE", "http://localhost:8000")
LLM_MODEL = os.getenv("INGEST_LLM_MODEL", "deepseek/deepseek-chat")
CHUNK_TOKEN_BUDGET = int(os.getenv("INGEST_CHUNK_TOKEN_BUDGET", "1800"))

AR5IV_BASE = "https://ar5iv.labs.arxiv.org/html"
ARXIV_DELAY_SECONDS = 3.0  # arXiv API politeness pacing
```

- [ ] **Step 3: Add to `.env.example`** (after the existing LLM key lines)

```bash
# M2 ingest (producer-side seed tool)
DEEPSEEK_API_KEY=
INGEST_LLM_MODEL=deepseek/deepseek-chat
```

- [ ] **Step 4: Sanity-check import and commit**

Run: `pixi run python -c "from ingest import config; print(config.LLM_MODEL)"`
Expected: `deepseek/deepseek-chat` (or the .env override).

```bash
git add ingest/ .env.example
git commit -m "feat(M2): ingest package scaffold + env-driven config (DeepSeek extractor)"
```

### Task 5: Claim extractor (milestone T1 — first failing test)

**Files:**
- Create: `ingest/extract.py`
- Test: `ingest/tests/test_extract.py`

- [ ] **Step 1: Write the failing tests**

`ingest/tests/test_extract.py`:

```python
import json

import pytest

from ingest import extract


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


def _stub_acompletion(responses):
    """Return an async stub cycling through canned response payloads.

    Each item is either a string (LLM content) or an Exception to raise.
    """
    calls = []

    async def stub(**kwargs):
        calls.append(kwargs)
        item = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return _Resp(item)

    stub.calls = calls
    return stub


VALID = json.dumps(
    [
        {"text": "The Transformer achieves 28.4 BLEU on WMT14 EN-DE", "claim_type": "empirical"},
        {"text": "Self-attention replaces recurrence entirely", "claim_type": "methodological"},
    ]
)


async def test_extracts_valid_claims(monkeypatch):
    monkeypatch.setattr(extract, "acompletion", _stub_acompletion([VALID]))
    claims = await extract.extract_claims("some chunk", "Attention Is All You Need")
    assert len(claims) == 2
    assert claims[0]["claim_type"] == "empirical"
    assert claims[1]["text"].startswith("Self-attention")


async def test_strips_markdown_fences(monkeypatch):
    monkeypatch.setattr(extract, "acompletion", _stub_acompletion([f"```json\n{VALID}\n```"]))
    claims = await extract.extract_claims("chunk", "title")
    assert len(claims) == 2


async def test_drops_malformed_entries_keeps_valid(monkeypatch):
    mixed = json.dumps(
        [
            {"text": "Valid claim", "claim_type": "conceptual"},
            {"text": "", "claim_type": "empirical"},          # empty text
            {"text": "Bad type", "claim_type": "speculative"},  # invalid type
            {"claim_type": "empirical"},                        # missing text
            "not a dict",
        ]
    )
    monkeypatch.setattr(extract, "acompletion", _stub_acompletion([mixed]))
    claims = await extract.extract_claims("chunk", "title")
    assert claims == [{"text": "Valid claim", "claim_type": "conceptual"}]


async def test_unparseable_retries_once_then_empty(monkeypatch):
    stub = _stub_acompletion(["not json at all", "still not json"])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert claims == []
    assert len(stub.calls) == 2


async def test_llm_error_then_success_recovers(monkeypatch):
    stub = _stub_acompletion([RuntimeError("rate limited"), VALID])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert len(claims) == 2
    assert len(stub.calls) == 2


async def test_empty_array_is_valid_no_retry(monkeypatch):
    stub = _stub_acompletion(["[]"])
    monkeypatch.setattr(extract, "acompletion", stub)
    claims = await extract.extract_claims("chunk", "title")
    assert claims == []
    assert len(stub.calls) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_extract.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.extract`.

- [ ] **Step 3: Implement `ingest/extract.py`**

```python
"""Claim extractor — calls LiteLLM directly (producer-side; never imports backend.*)."""
import json
import logging

from litellm import acompletion

from ingest.config import LLM_MODEL

logger = logging.getLogger(__name__)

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
                model=model,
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_extract.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add ingest/extract.py ingest/tests/test_extract.py
git commit -m "feat(M2): claim extractor — LiteLLM/DeepSeek, typed claims, retry-once (T1+T3)"
```

### Task 6: ar5iv body parser

**Files:**
- Create: `ingest/body.py`, `ingest/tests/fixtures/ar5iv_sample.html`
- Test: `ingest/tests/test_body.py`

- [ ] **Step 1: Create the fixture** `ingest/tests/fixtures/ar5iv_sample.html`

```html
<!DOCTYPE html>
<html>
<head><title>Sample Paper</title><style>.x{color:red}</style></head>
<body>
<header class="ltx_page_header">ar5iv navigation chrome</header>
<article>
  <div class="ltx_authors">Alice Author, Bob Builder</div>
  <section class="ltx_section" id="S1">
    <h2 class="ltx_title">1 Introduction</h2>
    <p>Self-attention scales quadratically with sequence length.</p>
    <figure><figcaption>Figure 1: should be stripped</figcaption></figure>
    <section class="ltx_subsection" id="S1.SS1">
      <h3 class="ltx_title">1.1 Motivation</h3>
      <p>Recurrence prevents parallelization within training examples.</p>
    </section>
  </section>
  <section class="ltx_section" id="S2">
    <h2 class="ltx_title">2 Results</h2>
    <p>The model achieves 28.4 BLEU on WMT14 EN-DE.</p>
    <table><tr><td>tabular junk</td></tr></table>
  </section>
  <section class="ltx_bibliography" id="bib">
    <h2>References</h2>
    <p>[1] Vaswani et al. Attention Is All You Need.</p>
  </section>
</article>
<footer class="ltx_page_footer">Generated by LaTeXML</footer>
</body>
</html>
```

- [ ] **Step 2: Write the failing tests**

`ingest/tests/test_body.py`:

```python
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
    assert "Vaswani" not in all_text        # bibliography
    assert "Figure 1" not in all_text       # figure caption
    assert "tabular junk" not in all_text   # table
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
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_body.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.body`.

- [ ] **Step 4: Implement `ingest/body.py`**

```python
"""ar5iv body fetch + section-aware parse.

Returns [{section_title, text}] preserving top-level <section class="ltx_section">
boundaries (nested subsections stay inside their parent's text), or None when the
paper has no usable render — caller falls back to abstract-only.
"""
import logging
import re

import httpx
from bs4 import BeautifulSoup

from ingest.config import AR5IV_BASE

logger = logging.getLogger(__name__)

_STRIP_TAGS = ("script", "style", "nav", "figure", "figcaption", "math", "table", "cite")
_STRIP_CLASSES = (
    "ltx_bibliography",
    "ltx_page_footer",
    "ltx_page_header",
    "ltx_authors",
    "ltx_dates",
    "ltx_role_affiliation",
    "ltx_note",
    "ltx_appendix",
    "ltx_acknowledgement",
    "ltx_tag",
)
_HEADING = re.compile(r"^h[1-6]$")


def _clean(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def parse_sections(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_STRIP_TAGS)):
        tag.decompose()
    for cls in _STRIP_CLASSES:
        for el in soup.find_all(class_=cls):
            el.decompose()

    sections = []
    for sec in soup.find_all("section", class_="ltx_section"):
        heading = sec.find(_HEADING)
        title = heading.get_text(" ", strip=True) if heading else "Untitled"
        if heading:
            heading.decompose()  # keep the title out of the body text
        text = _clean(sec.get_text("\n"))
        if text:
            sections.append({"section_title": title, "text": text})
    return sections


async def fetch_sections(http: httpx.AsyncClient, arxiv_id: str) -> list[dict] | None:
    url = f"{AR5IV_BASE}/{arxiv_id}"
    try:
        r = await http.get(url, timeout=30, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as e:
        logger.warning("ar5iv fetch failed for %s: %s", arxiv_id, e)
        return None
    sections = parse_sections(r.text)
    return sections or None
```

Note: nested subsection *headings* (e.g. "1.1 Motivation") remain in the parent text — only the top-level heading is removed. That's fine; they're prose to the extractor.

- [ ] **Step 5: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_body.py -v`
Expected: PASS (6 tests).

- [ ] **Step 6: Commit**

```bash
git add ingest/body.py ingest/tests/test_body.py ingest/tests/fixtures/ar5iv_sample.html
git commit -m "feat(M2): ar5iv body parser — section-aware, reference/figure stripping"
```

### Task 7: Chunker

**Files:**
- Create: `ingest/chunk.py`
- Test: `ingest/tests/test_chunk.py`

- [ ] **Step 1: Write the failing tests**

`ingest/tests/test_chunk.py`:

```python
from ingest import chunk


def test_abstract_is_chunk_zero():
    chunks = chunk.build_chunks("The abstract.", [{"section_title": "Intro", "text": "Body."}])
    assert chunks[0] == {"section_title": "Abstract", "text": "The abstract."}
    assert chunks[1]["section_title"] == "Intro"


def test_no_sections_abstract_only():
    chunks = chunk.build_chunks("Only the abstract.", None)
    assert len(chunks) == 1
    assert chunks[0]["section_title"] == "Abstract"


def test_small_sections_pass_through():
    sections = [
        {"section_title": "A", "text": "short"},
        {"section_title": "B", "text": "also short"},
    ]
    chunks = chunk.build_chunks("abs", sections, budget=100)
    assert [c["section_title"] for c in chunks] == ["Abstract", "A", "B"]


def test_oversized_section_split_by_paragraph():
    paras = [f"Paragraph {i} " + "word " * 50 for i in range(10)]  # ~64 tokens each
    sections = [{"section_title": "Long", "text": "\n\n".join(paras)}]
    chunks = chunk.build_chunks("abs", sections, budget=150)
    parts = [c for c in chunks if c["section_title"].startswith("Long (part")]
    assert len(parts) >= 3
    # every split part respects the budget
    assert all(chunk.estimate_tokens(p["text"]) <= 150 for p in parts)
    # no text lost
    rejoined = "\n\n".join(p["text"] for p in parts)
    for i in range(10):
        assert f"Paragraph {i}" in rejoined


def test_single_paragraph_larger_than_budget_still_emitted():
    sections = [{"section_title": "Huge", "text": "word " * 1000}]  # ~1250 tokens, no \n\n
    chunks = chunk.build_chunks("abs", sections, budget=100)
    assert any(c["section_title"].startswith("Huge") for c in chunks)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_chunk.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.chunk`.

- [ ] **Step 3: Implement `ingest/chunk.py`**

```python
"""Sections → extraction chunks under a token budget. Abstract is always chunk 0."""
from ingest.config import CHUNK_TOKEN_BUDGET


def estimate_tokens(text: str) -> int:
    return len(text) // 4  # ~4 chars/token heuristic — only used for budgeting


def _split_oversized(title: str, text: str, budget: int) -> list[dict]:
    chunks: list[dict] = []
    buf: list[str] = []
    buf_tokens = 0
    part = 1
    for para in text.split("\n\n"):
        para_tokens = estimate_tokens(para)
        if buf and buf_tokens + para_tokens > budget:
            chunks.append(
                {"section_title": f"{title} (part {part})", "text": "\n\n".join(buf)}
            )
            buf, buf_tokens, part = [], 0, part + 1
        # a single paragraph over budget is emitted as its own oversized chunk
        buf.append(para)
        buf_tokens += para_tokens
    if buf:
        chunks.append(
            {"section_title": f"{title} (part {part})", "text": "\n\n".join(buf)}
        )
    return chunks


def build_chunks(
    abstract: str, sections: list[dict] | None, budget: int = CHUNK_TOKEN_BUDGET
) -> list[dict]:
    chunks = [{"section_title": "Abstract", "text": abstract}]
    for sec in sections or []:
        if estimate_tokens(sec["text"]) <= budget:
            chunks.append(dict(sec))
        else:
            chunks.extend(_split_oversized(sec["section_title"], sec["text"], budget))
    return chunks
```

Known acceptable edge: a single paragraph exceeding the budget is emitted whole (its parts test asserts presence, not budget). DeepSeek's context window dwarfs any real paragraph.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_chunk.py -v`
Expected: PASS (5 tests). Note `test_oversized_section_split_by_paragraph` asserts the budget on *split* parts only — paragraphs in that fixture are each under budget, so all parts comply.

- [ ] **Step 5: Commit**

```bash
git add ingest/chunk.py ingest/tests/test_chunk.py
git commit -m "feat(M2): chunker — abstract chunk 0, sections under token budget, paragraph split"
```

---

## Chunk 3: Discovery, Platform client, orchestrator, wiring

### Task 8: arXiv discovery

**Files:**
- Create: `ingest/arxiv.py`
- Test: `ingest/tests/test_arxiv.py`

- [ ] **Step 1: Write the failing tests**

`ingest/tests/test_arxiv.py`:

```python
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
    assert p["arxiv_id"] == "2406.01234"                      # version stripped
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_arxiv.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.arxiv` (the bare `arxiv` package shadows nothing; `ingest.arxiv` is the new module).

- [ ] **Step 3: Implement `ingest/arxiv.py`**

```python
"""arXiv discovery via the official Atom API.

The `arxiv` package handles pagination and politeness pacing; we sort by
submission date (newest first) — "most recent N in category" is the M2 seed set.
"""
import logging
import re

import arxiv

from ingest.config import ARXIV_DELAY_SECONDS

logger = logging.getLogger(__name__)

_VERSION_SUFFIX = re.compile(r"v\d+$")


def _base_id(short_id: str) -> str:
    return _VERSION_SUFFIX.sub("", short_id)


def discover(domain: str, count: int, client=None) -> list[dict]:
    client = client or arxiv.Client(
        page_size=100, delay_seconds=ARXIV_DELAY_SECONDS, num_retries=5
    )
    search = arxiv.Search(
        query=f"cat:{domain}",
        max_results=count,
        sort_by=arxiv.SortCriterion.SubmittedDate,
    )
    papers = []
    for result in client.results(search):
        arxiv_id = _base_id(result.get_short_id())
        papers.append(
            {
                "arxiv_id": arxiv_id,
                "title": result.title,
                "authors": [a.name for a in result.authors],
                "abstract": result.summary,
                "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
                "date": result.published.date().isoformat() if result.published else None,
            }
        )
    logger.info("discovered %d papers for cat:%s", len(papers), domain)
    return papers
```

(`arxiv.Client.results` already retries with exponential backoff via `num_retries`; an exhausted retry raises — the orchestrator lets that abort the run with a clear message, per the spec's error table.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_arxiv.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add ingest/arxiv.py ingest/tests/test_arxiv.py
git commit -m "feat(M2): arXiv discovery — Atom API by category, canonical unversioned ids"
```

### Task 9: Platform client

**Files:**
- Create: `ingest/client.py`
- Test: `ingest/tests/test_client.py`

- [ ] **Step 1: Write the failing tests**

`ingest/tests/test_client.py`:

```python
import json

import httpx

from ingest.client import PlatformClient


def _client_with(handler):
    return PlatformClient(
        base_url="http://test", transport=httpx.MockTransport(handler)
    )


async def test_health_ok():
    c = _client_with(lambda req: httpx.Response(200, json={"status": "ok"}))
    assert await c.health() is True
    await c.aclose()


async def test_health_down():
    def handler(req):
        raise httpx.ConnectError("refused")

    c = _client_with(handler)
    assert await c.health() is False
    await c.aclose()


async def test_source_already_seeded_true():
    c = _client_with(
        lambda req: httpx.Response(200, json={"claim_count": 3, "url": "u"})
    )
    assert await c.source_already_seeded("https://arxiv.org/abs/1") is True
    await c.aclose()


async def test_source_not_found_means_not_seeded():
    c = _client_with(lambda req: httpx.Response(404))
    assert await c.source_already_seeded("https://arxiv.org/abs/2") is False
    await c.aclose()


async def test_source_zero_claims_means_not_seeded():
    c = _client_with(lambda req: httpx.Response(200, json={"claim_count": 0}))
    assert await c.source_already_seeded("https://arxiv.org/abs/3") is False
    await c.aclose()


async def test_submit_claim_payload_and_success():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(201, json={"id": "x"})

    c = _client_with(handler)
    ok = await c.submit_claim(
        text="T", claim_type="empirical",
        source_url="https://arxiv.org/abs/4", source_title="Paper",
    )
    assert ok is True
    assert seen["path"] == "/claims"
    assert seen["body"] == {
        "text": "T",
        "claim_type": "empirical",
        "source_url": "https://arxiv.org/abs/4",
        "source_type": "arxiv",
        "source_title": "Paper",
    }
    await c.aclose()


async def test_submit_claim_failure_returns_false():
    c = _client_with(lambda req: httpx.Response(500))
    ok = await c.submit_claim(
        text="T", claim_type="empirical", source_url="u", source_title=None
    )
    assert ok is False
    await c.aclose()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_client.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.client`.

- [ ] **Step 3: Implement `ingest/client.py`**

```python
"""HTTP client for the Platform public API — the ingester's only seam to the backend."""
import logging

import httpx

from ingest.config import API_BASE

logger = logging.getLogger(__name__)


class PlatformClient:
    def __init__(self, base_url: str = API_BASE, transport=None):
        self._http = httpx.AsyncClient(base_url=base_url, timeout=30, transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def health(self) -> bool:
        try:
            r = await self._http.get("/health", timeout=5)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def source_already_seeded(self, abs_url: str) -> bool:
        """Idempotency check: a source with at least one claim is 'seeded' (spec:
        per-source, all-or-nothing — partial papers are not topped up)."""
        r = await self._http.get("/sources", params={"url": abs_url})
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return r.json()["claim_count"] > 0

    async def submit_claim(
        self, text: str, claim_type: str, source_url: str, source_title: str | None
    ) -> bool:
        payload = {
            "text": text,
            "claim_type": claim_type,
            "source_url": source_url,
            "source_type": "arxiv",
            "source_title": source_title,
        }
        try:
            r = await self._http.post("/claims", json=payload)
            r.raise_for_status()
            return True
        except httpx.HTTPError as e:
            logger.warning("submit_claim failed (%.60s…): %s", text, e)
            return False
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_client.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add ingest/client.py ingest/tests/test_client.py
git commit -m "feat(M2): PlatformClient — health, source idempotency lookup, claim submit"
```

### Task 10: Seed orchestrator + CLI

**Files:**
- Create: `ingest/seed.py`
- Test: `ingest/tests/test_seed.py`

- [ ] **Step 1: Write the failing tests**

`ingest/tests/test_seed.py`:

```python
import httpx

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
    try:
        await seed.run("cs.AI", 1, client=fake, http=httpx.AsyncClient())
        assert False, "expected SystemExit"
    except SystemExit:
        pass
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pixi run python -m pytest ingest/tests/test_seed.py -v`
Expected: FAIL — `ModuleNotFoundError: ingest.seed`.

- [ ] **Step 3: Implement `ingest/seed.py`**

```python
"""M2 seed orchestrator + CLI — the degenerate single-agent Lab.

Per paper: idempotency check → ar5iv body (fallback: abstract-only) → chunk →
extract → POST /claims. All dedup (in-paper and cross-paper) is the Platform
resolver's job — this tool deliberately submits duplicates.

Run: pixi run seed -- --domain cs.AI --count 500
"""
import argparse
import asyncio
import logging
from dataclasses import dataclass

import httpx

from ingest import arxiv as discovery
from ingest import body, chunk, extract
from ingest.client import PlatformClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


@dataclass
class RunSummary:
    papers_seeded: int = 0
    papers_skipped: int = 0
    papers_abstract_only: int = 0
    papers_failed: int = 0
    claims_submitted: int = 0
    claims_failed: int = 0


async def seed_paper(
    paper: dict, client: PlatformClient, http: httpx.AsyncClient, summary: RunSummary
) -> None:
    if await client.source_already_seeded(paper["abs_url"]):
        logger.info("SKIP (already seeded): %s", paper["arxiv_id"])
        summary.papers_skipped += 1
        return

    sections = await body.fetch_sections(http, paper["arxiv_id"])
    if sections is None:
        summary.papers_abstract_only += 1
        logger.info("abstract-only fallback: %s", paper["arxiv_id"])

    submitted = failed = 0
    for ch in chunk.build_chunks(paper["abstract"], sections):
        for cl in await extract.extract_claims(ch["text"], paper["title"]):
            ok = await client.submit_claim(
                text=cl["text"],
                claim_type=cl["claim_type"],
                source_url=paper["abs_url"],
                source_title=paper["title"],
            )
            submitted += ok
            failed += not ok

    summary.claims_submitted += submitted
    summary.claims_failed += failed
    if submitted:
        summary.papers_seeded += 1
    else:
        summary.papers_failed += 1
        logger.warning("no claims submitted for %s", paper["arxiv_id"])


async def run(
    domain: str,
    count: int,
    client: PlatformClient | None = None,
    http: httpx.AsyncClient | None = None,
) -> RunSummary:
    summary = RunSummary()
    client = client or PlatformClient()
    http = http or httpx.AsyncClient()
    try:
        if not await client.health():
            raise SystemExit("Platform API not reachable — is `pixi run dev` running?")
        papers = discovery.discover(domain, count)
        for i, paper in enumerate(papers, 1):
            logger.info(
                "[%d/%d] %s — %.70s", i, len(papers), paper["arxiv_id"], paper["title"]
            )
            try:
                await seed_paper(paper, client, http, summary)
            except Exception as e:
                summary.papers_failed += 1
                logger.error("paper %s failed: %s", paper["arxiv_id"], e)
    finally:
        await client.aclose()
        await http.aclose()
    logger.info(
        "DONE — papers: seeded=%d skipped=%d abstract_only=%d failed=%d | "
        "claims: submitted=%d failed=%d",
        summary.papers_seeded,
        summary.papers_skipped,
        summary.papers_abstract_only,
        summary.papers_failed,
        summary.claims_submitted,
        summary.claims_failed,
    )
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description="Seed the Platform with arXiv claims.")
    p.add_argument("--domain", default="cs.AI", help="arXiv category, e.g. cs.AI")
    p.add_argument("--count", type=int, default=500, help="number of papers")
    args = p.parse_args()
    asyncio.run(run(args.domain, args.count))


if __name__ == "__main__":
    main()
```

(`discovery.discover` is synchronous and blocks the loop during paging — acceptable: it runs once, up front, in a single-purpose CLI with nothing else scheduled.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pixi run python -m pytest ingest/tests/test_seed.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add ingest/seed.py ingest/tests/test_seed.py
git commit -m "feat(M2): seed orchestrator + CLI — idempotent, abstract fallback, run summary"
```

### Task 11: Wiring — pixi tasks, CLAUDE.md

**Files:**
- Modify: `pixi.toml`, `CLAUDE.md`

- [ ] **Step 1: pixi tasks**

In `pixi.toml` `[tasks]`, change the `test` task and add `seed` back:

```toml
test = "pytest backend/tests ingest/tests -v"
seed = "PYTHONPATH=. python -m ingest.seed"
```

- [ ] **Step 2: Verify both tasks**

Run: `pixi run test`
Expected: full backend + ingest suite PASS (ingest tests need no DB; backend DB tests skip if the stack is down).

Run: `pixi run seed -- --count 1` **with the API stopped**
Expected: exits with "Platform API not reachable — is `pixi run dev` running?" — proves CLI wiring without touching the network/LLM.

- [ ] **Step 3: Update CLAUDE.md**

In the *Key directories* block, add after the `backend/` tree:

```
ingest/            # M2 producer-side seed tool (no backend imports; HTTP-only seam)
  arxiv.py         # discovery (Atom API), body.py (ar5iv), chunk.py, extract.py (LLM)
  client.py        # PlatformClient; seed.py = orchestrator/CLI
```

In the *Commands* block, add under Development:

```bash
pixi run seed -- --domain cs.AI --count 500   # M2 arXiv claim seeding (needs dev server up)
```

- [ ] **Step 4: Commit**

```bash
git add pixi.toml CLAUDE.md
git commit -m "chore(M2): wire pixi seed/test tasks, document ingest/ in CLAUDE.md"
```

---

## Chunk 4: Verification + smoke run (guardrail gate)

### Task 12: Full verification pass

- [ ] **Step 1: Full suite, lint, format**

Prerequisite: `docker compose up -d` (backend DB tests skip gracefully when the stack is down, but a full green run requires it; lint/fmt need nothing).

Run: `pixi run test && pixi run lint && pixi run fmt-check`
Expected: all PASS/clean. Fix anything that isn't before proceeding.

- [ ] **Step 2: Boundary check — ingest must not import backend**

Run: `grep -rn "from backend\|import backend" ingest/`
Expected: no output. Any hit is a violation of the producer/platform seam — fix it.

### Task 13: Smoke run (milestone T6) — STOP at guardrail

Requires: `docker compose up -d`, a `DEEPSEEK_API_KEY` in `.env`, dev server + worker running.

- [ ] **Step 1: Stack up**

```bash
docker compose up -d
pixi run dev   # in background; worker starts with the app
```

Verify: `curl -s localhost:8000/health` → 200.

- [ ] **Step 2: 5-paper smoke**

Run: `pixi run seed -- --domain cs.AI --count 5`
Expected: run summary logs with `seeded=5` (or fallbacks noted), `claims submitted > 0`, zero unexplained failures.

- [ ] **Step 3: Guardrail eyeball (MANDATORY before the 500-run, per spec)**

Run each check (postgres service name is `postgres`, db/user `ras`):

```bash
# Resolve queue draining? (no runaway re-enqueue loop)
docker compose exec postgres psql -U ras -d ras -c \
  "SELECT status, COUNT(*) FROM jobs GROUP BY status ORDER BY status;"

# Merge rate sane? (in-paper duplicates should merge; everything merging into one node = bad stance prompt)
docker compose exec postgres psql -U ras -d ras -c \
  "SELECT (SELECT COUNT(*) FROM claim_merges) AS merges, COUNT(*) AS claims FROM claims;"

# Claim quality: atomic + falsifiable texts, sensible claim_types, arxiv.org/abs/ source refs
curl -s "localhost:8000/claims?tag=arxiv-seed&limit=20" | jq '.items[] | {text, claim_type, confidence}'

# Spot-check 2–3 merged tombstones — merge targets genuinely equivalent?
docker compose exec postgres psql -U ras -d ras -c \
  "SELECT from_claim_id, into_claim_id FROM claim_merges LIMIT 3;"
curl -s localhost:8000/claims/<from_claim_id> | jq .
curl -s localhost:8000/claims/<into_claim_id> | jq '.text'
```

- [ ] **Step 4: Report findings and STOP**

Produce a guardrail report for human review in this shape:

```
Guardrail Report — smoke run (<date>, 5 papers)
- Job queue by status: pending=… running=… done=… failed=…
- Merges: <merge_count> across <claim_count> claims
- Sample claims (5–10): text + claim_type + source url
- Tombstone spot-checks: <from → into pairs, equivalent? yes/no>
- Anomalies: <anything unexpected>
- Recommendation: PASS / NEEDS REVIEW / FAIL
```

**Do not launch the 500-paper seed (T7)** — that is explicitly gated on human go-ahead.

- [ ] **Step 5: Update milestone + spec status, commit**

In `planning/milestones/M2-arxiv-extraction.md`: check off T1–T6, set Status to `Smoke-verified — awaiting full seed (T7)`. In the design spec, set Status to `Implemented (T7 pending)`.

```bash
git add planning/milestones/M2-arxiv-extraction.md docs/superpowers/specs/2026-06-01-m2-arxiv-extraction-design.md
git commit -m "docs(M2): mark T1–T6 complete — smoke-verified, full seed gated on review"
```
