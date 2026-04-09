# arXiv Seed Ingestion Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a parameterizable script that ingests the top 1000 cs.AI papers from arXiv (500 recent, 500 classics) into rCiv as first-class papers, tagged `[arxiv-seed]`, enqueued for verification.

**Architecture:** Standalone async script at `scripts/seed_arxiv.py`. Fetches arXiv IDs via the `arxiv` Python library, enriches with citation counts from Semantic Scholar's `/paper/batch` endpoint, sorts by citation count, maps abstracts to the `papers` table schema, inserts into PostgreSQL + Graphiti, enqueues for verification. Idempotent — deduplicates by `arxiv_id` stored in `metadata`.

**Tech Stack:** `arxiv` (PyPI), `httpx` (already in deps), `asyncpg` via existing `backend.db.postgres`, `backend.db.graphiti_client`, `backend.worker.enqueue`

---

### Task 1: Add `arxiv` to dependencies

**Files:**
- Modify: `pixi.toml`

**Step 1: Add arxiv to pypi-dependencies**

In `pixi.toml`, under `[pypi-dependencies]`, add:

```toml
arxiv = ">=2.1"
```

**Step 2: Install**

```bash
pixi install
```

Expected: resolves without error.

**Step 3: Commit**

```bash
git add pixi.toml pixi.lock
git commit -m "chore: add arxiv dependency"
```

---

### Task 2: Write the fetcher tests

**Files:**
- Create: `scripts/__init__.py` (empty)
- Create: `scripts/tests/__init__.py` (empty)
- Create: `scripts/tests/test_seed_arxiv.py`

**Step 1: Write failing tests for the field mapper**

```python
# scripts/tests/test_seed_arxiv.py
import pytest
from scripts.seed_arxiv import map_to_paper


def test_map_basic_fields():
    paper = {
        "arxiv_id": "2301.00001",
        "title": "Attention Is All You Need",
        "abstract": "We propose a new architecture. It works well. More details follow.",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["title"] == "Attention Is All You Need"
    assert result["findings"] == paper["abstract"]
    assert result["domain"] == "cs.AI"
    assert result["hypothesis"] == "We propose a new architecture."
    assert result["methodology"] == "See full abstract"


def test_map_hypothesis_falls_back_on_no_period():
    paper = {
        "arxiv_id": "2301.00002",
        "title": "A Paper",
        "abstract": "No period in this abstract",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["hypothesis"] == "No period in this abstract"


def test_map_metadata():
    paper = {
        "arxiv_id": "2301.00003",
        "title": "Test",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    result = map_to_paper(paper)
    assert result["metadata"]["tags"] == ["arxiv-seed"]
    assert result["metadata"]["arxiv_id"] == "2301.00003"
    assert result["confidence_score"] == 0.7
```

**Step 2: Run to confirm failure**

```bash
pixi run pytest scripts/tests/test_seed_arxiv.py -v
```

Expected: `ImportError: cannot import name 'map_to_paper'`

---

### Task 3: Implement `map_to_paper` and scaffold the script

**Files:**
- Create: `scripts/seed_arxiv.py`

**Step 1: Write the script with `map_to_paper`**

```python
"""
arXiv seed ingestion script.

Usage:
    pixi run python scripts/seed_arxiv.py --domain cs.AI --recent 500 --classic 500

Fetches the most-cited cs.AI papers from arXiv (via Semantic Scholar for
citation counts), inserts them into PostgreSQL + Graphiti, and enqueues
for verification. Idempotent — skips papers already present by arxiv_id.
"""
import argparse
import asyncio
import json
import logging
from datetime import datetime, timezone

import arxiv
import httpx

from backend.config import settings
from backend.db.graphiti_client import init_graphiti
from backend.db.init import init_postgres
from backend.db.postgres import init_pool, get_pool
from backend.worker import enqueue
from graphiti_core.nodes import EpisodeType

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

SEMANTIC_SCHOLAR_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
INITIAL_SCORE = 0.7


def map_to_paper(paper: dict) -> dict:
    """Map a raw arXiv paper dict to the papers table schema."""
    abstract = paper["abstract"]
    dot = abstract.find(".")
    hypothesis = abstract[: dot + 1].strip() if dot != -1 else abstract

    return {
        "title": paper["title"],
        "hypothesis": hypothesis,
        "methodology": "See full abstract",
        "findings": abstract,
        "domain": paper["domain"],
        "confidence_score": INITIAL_SCORE,
        "metadata": {
            "tags": ["arxiv-seed"],
            "arxiv_id": paper["arxiv_id"],
            "rejection_reasons": [],
            "challenge_count": 0,
            "review_count": 0,
        },
    }


async def fetch_arxiv_ids(domain: str, max_results: int, date_filter: str | None) -> list[dict]:
    """Fetch papers from arXiv for a domain, returning raw metadata."""
    query = f"cat:{domain}"
    if date_filter:
        query += f" AND submittedDate:{date_filter}"

    client = arxiv.Client()
    search = arxiv.Search(
        query=query,
        max_results=max_results * 3,  # overfetch — we'll sort by citations and trim
        sort_by=arxiv.SortCriterion.SubmittedDate,
        sort_order=arxiv.SortOrder.Descending,
    )

    papers = []
    for result in client.results(search):
        arxiv_id = result.entry_id.split("/abs/")[-1]
        papers.append({
            "arxiv_id": arxiv_id,
            "title": result.title,
            "abstract": result.summary.replace("\n", " ").strip(),
            "domain": domain,
        })

    return papers


async def enrich_with_citations(papers: list[dict]) -> list[dict]:
    """Add citation counts to papers via Semantic Scholar batch API."""
    ids = [f"ArXiv:{p['arxiv_id']}" for p in papers]
    enriched = {p["arxiv_id"]: p for p in papers}

    async with httpx.AsyncClient(timeout=30.0) as client:
        # Semantic Scholar accepts 500 IDs per request
        for i in range(0, len(ids), 500):
            batch = ids[i : i + 500]
            resp = await client.post(
                SEMANTIC_SCHOLAR_BATCH,
                params={"fields": "citationCount,externalIds"},
                json={"ids": batch},
            )
            if resp.status_code != 200:
                logger.warning(f"Semantic Scholar batch {i} failed: {resp.status_code}")
                continue
            for item in resp.json():
                if not item:
                    continue
                ext = item.get("externalIds") or {}
                arxiv_id = ext.get("ArXiv")
                if arxiv_id and arxiv_id in enriched:
                    enriched[arxiv_id]["citation_count"] = item.get("citationCount", 0)

    for p in enriched.values():
        p.setdefault("citation_count", 0)

    return list(enriched.values())


async def already_seeded(conn, arxiv_id: str) -> bool:
    result = await conn.execute(
        "SELECT 1 FROM papers WHERE metadata->>'arxiv_id' = %s LIMIT 1",
        (arxiv_id,),
    )
    return await result.fetchone() is not None


async def insert_paper(conn, paper: dict) -> str | None:
    """Insert paper into PostgreSQL. Returns paper_id or None if duplicate."""
    mapped = map_to_paper(paper)

    if await already_seeded(conn, paper["arxiv_id"]):
        return None

    result = await conn.execute(
        """
        INSERT INTO papers (title, hypothesis, methodology, findings, domain,
                            confidence_score, metadata)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            mapped["title"],
            mapped["hypothesis"],
            mapped["methodology"],
            mapped["findings"],
            mapped["domain"],
            mapped["confidence_score"],
            json.dumps(mapped["metadata"]),
        ),
    )
    row = await result.fetchone()
    await conn.commit()
    return str(row[0])


async def ingest_to_graphiti(g, paper_id: str, paper: dict) -> None:
    mapped = map_to_paper(paper)
    try:
        await g.add_episode(
            name=mapped["title"],
            episode_body=json.dumps({
                "paper_id": paper_id,
                **{k: mapped[k] for k in ("title", "hypothesis", "methodology", "findings", "domain")},
            }),
            source=EpisodeType.json,
            source_description=f"arXiv seed — {paper['domain']}",
            reference_time=datetime.now(timezone.utc),
            group_id="papers",
        )
        pool = await get_pool()
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE papers SET graphiti_synced = TRUE WHERE id = %s", (paper_id,)
            )
            await conn.commit()
    except Exception as e:
        logger.warning(f"Graphiti ingest failed for {paper_id}: {e}")


async def seed(domain: str, recent: int, classic: int) -> None:
    await init_pool()
    await init_postgres()
    g = await init_graphiti()

    logger.info(f"Fetching {recent} recent papers for {domain}...")
    recent_papers = await fetch_arxiv_ids(domain, recent, "[20250101 TO 99991231]")
    recent_papers = await enrich_with_citations(recent_papers)
    recent_papers = sorted(recent_papers, key=lambda p: p["citation_count"], reverse=True)[:recent]

    logger.info(f"Fetching {classic} classic papers for {domain}...")
    classic_papers = await fetch_arxiv_ids(domain, classic, "[19900101 TO 20241231]")
    classic_papers = await enrich_with_citations(classic_papers)
    classic_papers = sorted(classic_papers, key=lambda p: p["citation_count"], reverse=True)[:classic]

    all_papers = {p["arxiv_id"]: p for p in recent_papers + classic_papers}.values()

    inserted = skipped = 0
    pool = await get_pool()
    for paper in all_papers:
        async with pool.connection() as conn:
            paper_id = await insert_paper(conn, paper)
        if paper_id is None:
            skipped += 1
            continue
        await ingest_to_graphiti(g, paper_id, paper)
        await enqueue(paper_id)
        inserted += 1
        logger.info(f"Inserted {paper['arxiv_id']} (citations={paper['citation_count']}) → {paper_id}")

    logger.info(f"Done. inserted={inserted} skipped={skipped}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed rCiv with arXiv papers")
    parser.add_argument("--domain", default="cs.AI")
    parser.add_argument("--recent", type=int, default=500)
    parser.add_argument("--classic", type=int, default=500)
    args = parser.parse_args()
    asyncio.run(seed(args.domain, args.recent, args.classic))
```

**Step 2: Run the mapper tests**

```bash
pixi run pytest scripts/tests/test_seed_arxiv.py -v
```

Expected: 3 tests PASS.

**Step 3: Commit**

```bash
git add scripts/ 
git commit -m "feat: arXiv seed script with field mapper"
```

---

### Task 4: Write integration tests for `already_seeded` and `insert_paper`

**Files:**
- Modify: `scripts/tests/test_seed_arxiv.py`

**Step 1: Add DB tests (uses the existing conftest PostgreSQL fixture)**

```python
# append to scripts/tests/test_seed_arxiv.py
import pytest_asyncio
from backend.tests.conftest import *  # noqa: F401,F403 — reuse DB fixtures

@pytest.mark.asyncio
async def test_insert_paper_inserts_and_returns_id(db_conn):
    paper = {
        "arxiv_id": "test.00001",
        "title": "Test Paper",
        "abstract": "This is a test. More text here.",
        "domain": "cs.AI",
    }
    from scripts.seed_arxiv import insert_paper
    paper_id = await insert_paper(db_conn, paper)
    assert paper_id is not None
    result = await db_conn.execute(
        "SELECT confidence_score, metadata->>'arxiv_id' FROM papers WHERE id = %s",
        (paper_id,),
    )
    row = await result.fetchone()
    assert row[0] == pytest.approx(0.7)
    assert row[1] == "test.00001"


@pytest.mark.asyncio
async def test_insert_paper_deduplicates(db_conn):
    paper = {
        "arxiv_id": "test.00002",
        "title": "Duplicate Paper",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    from scripts.seed_arxiv import insert_paper
    first = await insert_paper(db_conn, paper)
    second = await insert_paper(db_conn, paper)
    assert first is not None
    assert second is None


@pytest.mark.asyncio
async def test_paper_has_arxiv_seed_tag(db_conn):
    paper = {
        "arxiv_id": "test.00003",
        "title": "Tagged Paper",
        "abstract": "Abstract.",
        "domain": "cs.AI",
    }
    from scripts.seed_arxiv import insert_paper
    paper_id = await insert_paper(db_conn, paper)
    result = await db_conn.execute(
        "SELECT metadata->'tags' FROM papers WHERE id = %s", (paper_id,)
    )
    row = await result.fetchone()
    import json
    tags = row[0] if isinstance(row[0], list) else json.loads(row[0])
    assert "arxiv-seed" in tags
```

**Step 2: Run**

```bash
pixi run pytest scripts/tests/test_seed_arxiv.py -v
```

Expected: all 6 tests PASS.

**Step 3: Commit**

```bash
git add scripts/tests/test_seed_arxiv.py
git commit -m "test: arXiv seed DB insertion and deduplication"
```

---

### Task 5: Add `seed` pixi task and smoke test

**Files:**
- Modify: `pixi.toml`

**Step 1: Add seed task**

Under `[tasks]` in `pixi.toml`:

```toml
seed = "python scripts/seed_arxiv.py"
```

**Step 2: Smoke test with a tiny fetch (no real API keys needed in dry-run)**

```bash
pixi run seed --domain cs.AI --recent 2 --classic 2
```

Expected: script runs, logs 4 papers inserted (or skipped if already present), no crash.

**Step 3: Commit**

```bash
git add pixi.toml
git commit -m "chore: add seed task to pixi"
```

---

### Task 6: Full seed run

**Step 1: Run full seed**

```bash
pixi run seed --domain cs.AI --recent 500 --classic 500
```

Expected: ~1000 papers inserted, logged with arXiv IDs and citation counts. Takes 5–20 minutes depending on API rate limits.

**Step 2: Verify via API**

Start the server (`pixi run dev`) and check:

```bash
curl "http://localhost:8000/papers?domain=cs.AI&limit=5" | python -m json.tool
```

Expected: 5 papers returned with `status=preliminary`, `confidence_score=0.7`, `metadata.tags` containing `arxiv-seed`.

**Step 3: Commit**

No code changes — this is a data step. Nothing to commit.
