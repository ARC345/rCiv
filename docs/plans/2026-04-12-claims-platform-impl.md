# Claims Platform Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make claims the knowledge unit — extract AIDA-constrained claims from papers, store them as proposition nodes in Graphiti with typed stance edges, and surface them in queries ranked by confidence × relevance × recency.

**Architecture:** Papers remain the entry point. On ingest, an async `extract_claims` job runs an AIDA-constrained LLM prompt over the paper, writes proposition nodes to Graphiti via `add_triplet`, and records claims in PostgreSQL. The query layer searches over claim nodes and ranks results with `rank_claim()`.

**Tech Stack:** FastAPI, PostgreSQL (asyncpg via psycopg3), Graphiti (`add_triplet`, `EntityNode`, `EntityEdge`), LiteLLM, pytest

---

## Task 1: PostgreSQL Schema

**Files:**
- Modify: `backend/db/init.py`
- Modify: `backend/tests/test_init.py`

**Step 1: Write the failing test**

Add to `backend/tests/test_init.py`:

```python
@pytest.mark.asyncio
async def test_claims_table_exists():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'claims'
            ORDER BY column_name
        """)
        cols = {r[0] for r in await result.fetchall()}
    assert {"id", "paper_id", "text", "claim_type", "confidence_score",
            "status", "graphiti_node_uuid", "created_at", "updated_at"} <= cols


@pytest.mark.asyncio
async def test_papers_has_claims_extracted_column():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'papers' AND column_name = 'claims_extracted'
        """)
        row = await result.fetchone()
    assert row is not None


@pytest.mark.asyncio
async def test_jobs_has_claim_id_column():
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'jobs' AND column_name = 'claim_id'
        """)
        row = await result.fetchone()
    assert row is not None
```

**Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_init.py::test_claims_table_exists \
  backend/tests/test_init.py::test_papers_has_claims_extracted_column \
  backend/tests/test_init.py::test_jobs_has_claim_id_column -v
```

Expected: 3 failures — columns/table not found.

**Step 3: Add schema to `backend/db/init.py`**

After the existing `jobs` table creation, add:

```python
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                paper_id          UUID REFERENCES papers(id) ON DELETE CASCADE,
                text              TEXT NOT NULL,
                claim_type        TEXT NOT NULL CHECK (claim_type IN
                                      ('empirical', 'methodological', 'conceptual', 'boundary')),
                confidence_score  FLOAT NOT NULL,
                status            TEXT NOT NULL DEFAULT 'preliminary'
                                      CHECK (status IN
                                          ('preliminary', 'verified', 'disputed', 'retracted')),
                graphiti_node_uuid TEXT,
                created_at        TIMESTAMPTZ DEFAULT NOW(),
                updated_at        TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS claims_paper_id_idx ON claims (paper_id)
        """)
        await conn.execute("""
            ALTER TABLE papers
                ADD COLUMN IF NOT EXISTS claims_extracted BOOLEAN NOT NULL DEFAULT FALSE
        """)
        await conn.execute("""
            ALTER TABLE jobs
                ADD COLUMN IF NOT EXISTS claim_id UUID REFERENCES claims(id) ON DELETE CASCADE
        """)
```

**Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_init.py::test_claims_table_exists \
  backend/tests/test_init.py::test_papers_has_claims_extracted_column \
  backend/tests/test_init.py::test_jobs_has_claim_id_column -v
```

Expected: 3 PASS.

**Step 5: Commit**

```bash
git add backend/db/init.py backend/tests/test_init.py
git commit -m "feat: add claims table, claims_extracted + claim_id columns"
```

---

## Task 2: Claims Eval Harness

**Files:**
- Create: `backend/tests/fixtures/claim_pairs.json`
- Create: `backend/tests/test_claims_eval.py`

**Step 1: Create the fixture file**

Create `backend/tests/fixtures/claim_pairs.json`:

```json
[
  {
    "id": "paraphrase_attention",
    "a": "Self-attention scales quadratically with sequence length",
    "b": "Transformer attention is O(n²) in context length",
    "expected": "same",
    "note": "Same claim, different phrasing — should dedup"
  },
  {
    "id": "contradiction_compositionality",
    "a": "Transformers generalize compositionally",
    "b": "Transformers do not generalize compositionally",
    "expected": "contradiction",
    "note": "High embedding similarity but opposing polarity — must NOT merge"
  },
  {
    "id": "related_hallucination",
    "a": "LLMs hallucinate",
    "b": "GPT-4 hallucinates on factual queries 15% of the time",
    "expected": "related",
    "note": "General claim vs specific instantiation — RELATED_TO edge"
  },
  {
    "id": "unrelated_basic",
    "a": "Attention captures long-range dependencies",
    "b": "Batch normalization stabilizes training",
    "expected": "unrelated",
    "note": "Different domains — no relationship"
  },
  {
    "id": "paraphrase_scaling",
    "a": "Larger language models achieve better performance on reasoning tasks",
    "b": "Scaling model parameters improves reasoning benchmark scores",
    "expected": "same",
    "note": "Same methodological claim rephrased"
  },
  {
    "id": "contradiction_rlhf",
    "a": "RLHF reliably aligns model behaviour with human preferences",
    "b": "RLHF does not reliably align model behaviour with human preferences",
    "expected": "contradiction",
    "note": "Critical: embeddings will be close, polarity check must distinguish"
  }
]
```

**Step 2: Write the eval harness**

Create `backend/tests/test_claims_eval.py`:

```python
"""
Claims embedding evaluation harness.

Measures how well the embedder differentiates between claim pairs.
Integration tests require a running Graphiti/Ollama instance — they are
skipped automatically if unavailable.

Run:
    pixi run pytest backend/tests/test_claims_eval.py -v
"""
import json
import math
from pathlib import Path

import pytest

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "claim_pairs.json"
SAME_THRESHOLD = 0.92
RELATED_THRESHOLD = 0.75


def load_pairs():
    with open(FIXTURES_PATH) as f:
        return json.load(f)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    mag_a = math.sqrt(sum(x ** 2 for x in a))
    mag_b = math.sqrt(sum(x ** 2 for x in b))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def test_fixture_loads():
    """Fixture file exists and has required fields."""
    pairs = load_pairs()
    assert len(pairs) >= 4
    for p in pairs:
        assert {"id", "a", "b", "expected"} <= p.keys()
        assert p["expected"] in ("same", "contradiction", "related", "unrelated")


def test_fixture_has_both_contradiction_types():
    """At least one same-pair and one contradiction-pair must exist."""
    pairs = load_pairs()
    expected_types = {p["expected"] for p in pairs}
    assert "same" in expected_types
    assert "contradiction" in expected_types


@pytest.mark.asyncio
@pytest.mark.integration
async def test_same_pairs_have_high_similarity():
    """Paraphrase pairs should exceed SAME_THRESHOLD."""
    try:
        from backend.db.graphiti_client import get_graphiti
        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "same"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        assert sim >= SAME_THRESHOLD, (
            f"[{pair['id']}] Expected similarity >= {SAME_THRESHOLD}, got {sim:.3f}\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_contradiction_pairs_not_merged():
    """
    Contradiction pairs have high similarity — this test documents the threshold
    where they would incorrectly merge. They must be caught by polarity check.
    Fails if contradictions fall BELOW related threshold (would be missed entirely).
    """
    try:
        from backend.db.graphiti_client import get_graphiti
        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "contradiction"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        # Contradictions should be semantically close (same topic)
        # but must NOT be below related threshold (else we'd miss them)
        assert sim >= RELATED_THRESHOLD, (
            f"[{pair['id']}] Contradiction pair too dissimilar to detect: {sim:.3f}\n"
            f"  This pair would be missed by polarity check.\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unrelated_pairs_have_low_similarity():
    """Unrelated pairs should fall below RELATED_THRESHOLD."""
    try:
        from backend.db.graphiti_client import get_graphiti
        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = [p for p in load_pairs() if p["expected"] == "unrelated"]
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        assert sim < RELATED_THRESHOLD, (
            f"[{pair['id']}] Unrelated pair has unexpected high similarity: {sim:.3f}\n"
            f"  a: {pair['a']}\n  b: {pair['b']}"
        )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_print_similarity_report():
    """
    Prints a full similarity report for all pairs.
    Not a pass/fail test — useful for threshold calibration.
    Run with -s flag to see output.
    """
    try:
        from backend.db.graphiti_client import get_graphiti
        g = await get_graphiti()
    except Exception:
        pytest.skip("Graphiti unavailable")

    pairs = load_pairs()
    print("\n--- Claims Similarity Report ---")
    for pair in pairs:
        emb_a = await g.embedder.create(input_data=[pair["a"]])
        emb_b = await g.embedder.create(input_data=[pair["b"]])
        sim = cosine_similarity(emb_a, emb_b)
        flag = ""
        if pair["expected"] == "same" and sim < SAME_THRESHOLD:
            flag = " ⚠ BELOW SAME_THRESHOLD"
        elif pair["expected"] == "contradiction" and sim >= SAME_THRESHOLD:
            flag = " ⚠ WOULD MERGE (need polarity check)"
        elif pair["expected"] == "unrelated" and sim >= RELATED_THRESHOLD:
            flag = " ⚠ ABOVE RELATED_THRESHOLD"
        print(f"[{pair['expected']:13s}] {sim:.3f}  {pair['id']}{flag}")
    print("--- End Report ---\n")
```

**Step 3: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_claims_eval.py::test_fixture_loads \
  backend/tests/test_claims_eval.py::test_fixture_has_both_contradiction_types -v
```

Expected: 2 PASS (unit tests only, no Graphiti needed).

**Step 4: Commit**

```bash
git add backend/tests/fixtures/claim_pairs.json backend/tests/test_claims_eval.py
git commit -m "test: claims eval harness with labelled pairs and similarity report"
```

---

## Task 3: Claim Extractor Agent

**Files:**
- Create: `backend/agents/claim_extractor.py`
- Create: `backend/tests/test_claim_extractor.py`

**Step 1: Write the failing test**

Create `backend/tests/test_claim_extractor.py`:

```python
import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.claim_extractor import ClaimExtractorAgent


@pytest.fixture
def agent():
    return ClaimExtractorAgent(model="gpt-4o-mini")


@pytest.mark.asyncio
async def test_returns_list_of_claims(agent):
    mock_response = {
        "claims": [
            {"text": "Self-attention scales quadratically with sequence length",
             "type": "empirical", "stance": "supports"},
            {"text": "Sparse attention reduces complexity to O(n log n)",
             "type": "methodological", "stance": "supports"},
        ]
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            paper_id="test-id",
            title="Efficient Transformers",
            hypothesis="Sparse attention is more efficient",
            methodology="Compare FLOPs across attention variants",
            findings="Sparse attention reduces FLOPs by 40%",
            domain="cs.AI",
        )
    assert isinstance(result, list)
    assert len(result) == 2
    assert result[0]["text"] == "Self-attention scales quadratically with sequence length"
    assert result[0]["type"] == "empirical"
    assert result[0]["stance"] == "supports"


@pytest.mark.asyncio
async def test_filters_invalid_claim_types(agent):
    mock_response = {
        "claims": [
            {"text": "Valid claim", "type": "empirical", "stance": "supports"},
            {"text": "Bad type claim", "type": "unknown_type", "stance": "supports"},
        ]
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            paper_id="test-id", title="T", hypothesis="H",
            methodology="M", findings="F", domain="cs.AI",
        )
    assert len(result) == 1
    assert result[0]["text"] == "Valid claim"


@pytest.mark.asyncio
async def test_filters_invalid_stances(agent):
    mock_response = {
        "claims": [
            {"text": "Valid claim", "type": "conceptual", "stance": "supports"},
            {"text": "Bad stance", "type": "conceptual", "stance": "maybe"},
        ]
    }
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            paper_id="test-id", title="T", hypothesis="H",
            methodology="M", findings="F", domain="cs.AI",
        )
    assert len(result) == 1


@pytest.mark.asyncio
async def test_handles_empty_claims(agent):
    mock_response = {"claims": []}
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value=mock_response)):
        result = await agent.run(
            paper_id="test-id", title="T", hypothesis="H",
            methodology="M", findings="F", domain="cs.AI",
        )
    assert result == []


@pytest.mark.asyncio
async def test_handles_malformed_llm_response(agent):
    with patch.object(agent, "_call_llm_json", new=AsyncMock(return_value={})):
        result = await agent.run(
            paper_id="test-id", title="T", hypothesis="H",
            methodology="M", findings="F", domain="cs.AI",
        )
    assert result == []
```

**Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_claim_extractor.py -v
```

Expected: ImportError — module does not exist yet.

**Step 3: Implement `backend/agents/claim_extractor.py`**

```python
import logging
from backend.agents.base import BaseAgent

logger = logging.getLogger(__name__)

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}
_VALID_STANCES = {"supports", "contradicts", "qualifies"}

_SYSTEM_PROMPT = """\
You extract scientific claims from research papers.

Each claim must satisfy ALL four AIDA constraints:
- Atomic: describes exactly one thought. Cannot be broken into smaller claims.
- Independent: makes sense without any surrounding context or prior knowledge of the paper.
- Declarative: a factual statement, not a question or instruction.
- Absolute: no hedging language. Never use: might, could, suggests, appears, seems, may.

For each claim also identify:
- type: the epistemic category
  - empirical: specific, measurable, timestamped ("Model X achieves Y% on benchmark Z")
  - methodological: technique claims ("Method A outperforms B on task C")
  - conceptual: foundational assertions ("Attention captures long-range dependencies")
  - boundary: applicability limits ("Technique X works on A but fails at B scale")
- stance: how this paper relates to the proposition
  - supports: the paper provides evidence for this claim
  - contradicts: the paper provides evidence against this claim
  - qualifies: the paper limits or refines this claim

Extract only primary claims — the main assertions the paper makes or challenges.
Do not extract background facts or well-known definitions.

Respond with valid JSON only — no markdown, no prose outside JSON:
{
  "claims": [
    {"text": "...", "type": "empirical|methodological|conceptual|boundary", "stance": "supports|contradicts|qualifies"},
    ...
  ]
}
"""


class ClaimExtractorAgent(BaseAgent):
    async def run(self, paper_id: str, **kwargs) -> list[dict]:
        title = kwargs.get("title", "")
        hypothesis = kwargs.get("hypothesis", "")
        methodology = kwargs.get("methodology", "")
        findings = kwargs.get("findings", "")
        domain = kwargs.get("domain", "")

        user_prompt = (
            f"Paper ID: {paper_id}\n"
            f"Domain: {domain}\n"
            f"Title: {title}\n"
            f"Hypothesis: {hypothesis}\n"
            f"Methodology: {methodology}\n"
            f"Findings: {findings}\n\n"
            "Extract all primary claims as a JSON object with a 'claims' array."
        )

        result = await self._call_llm_json(_SYSTEM_PROMPT, user_prompt)
        raw_claims = result.get("claims", [])

        claims = []
        for c in raw_claims:
            if not isinstance(c, dict):
                continue
            text = c.get("text", "").strip()
            claim_type = c.get("type", "")
            stance = c.get("stance", "")
            if not text:
                continue
            if claim_type not in _VALID_TYPES:
                logger.warning("Skipping claim with invalid type %r: %s", claim_type, text[:60])
                continue
            if stance not in _VALID_STANCES:
                logger.warning("Skipping claim with invalid stance %r: %s", stance, text[:60])
                continue
            claims.append({"text": text, "type": claim_type, "stance": stance})

        return claims
```

**Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_claim_extractor.py -v
```

Expected: 5 PASS.

**Step 5: Commit**

```bash
git add backend/agents/claim_extractor.py backend/tests/test_claim_extractor.py
git commit -m "feat: ClaimExtractorAgent with AIDA-constrained prompt and validation"
```

---

## Task 4: Graphiti Claim Node Integration

**Files:**
- Create: `backend/db/claims_graph.py`
- Create: `backend/tests/test_claims_graph.py`

**Step 1: Write the failing test**

Create `backend/tests/test_claims_graph.py`:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from backend.db.claims_graph import add_claim_to_graph, STANCE_TO_RELATION


def test_stance_to_relation_map():
    """All valid stances have a relation name."""
    assert "supports" in STANCE_TO_RELATION
    assert "contradicts" in STANCE_TO_RELATION
    assert "qualifies" in STANCE_TO_RELATION
    # Relation names are uppercase
    for v in STANCE_TO_RELATION.values():
        assert v == v.upper()


@pytest.mark.asyncio
async def test_add_claim_calls_add_triplet():
    """add_claim_to_graph calls graphiti.add_triplet with correct types."""
    mock_graphiti = MagicMock()

    mock_result = MagicMock()
    mock_result.entity_edges = []
    mock_graphiti.add_triplet = AsyncMock(return_value=mock_result)

    node_uuid = await add_claim_to_graph(
        graphiti=mock_graphiti,
        paper_id="paper-123",
        paper_title="Test Paper",
        claim_text="Self-attention scales quadratically with sequence length",
        claim_type="empirical",
        stance="supports",
    )

    assert mock_graphiti.add_triplet.called
    call_args = mock_graphiti.add_triplet.call_args
    source_node, edge, target_node = call_args.args

    # Source is the paper node
    assert "paper-123" in source_node.name or "Test Paper" in source_node.name
    # Edge relation matches stance
    assert edge.name == "SUPPORTS"
    # Target is the claim proposition node
    assert "Self-attention" in target_node.name
    assert "Claim" in target_node.labels
    assert "empirical" in target_node.labels


@pytest.mark.asyncio
async def test_contradicts_stance_creates_correct_edge():
    mock_graphiti = MagicMock()
    mock_result = MagicMock()
    mock_result.entity_edges = []
    mock_graphiti.add_triplet = AsyncMock(return_value=mock_result)

    await add_claim_to_graph(
        graphiti=mock_graphiti,
        paper_id="paper-456",
        paper_title="Counter Paper",
        claim_text="Transformers generalize compositionally",
        claim_type="conceptual",
        stance="contradicts",
    )

    _, edge, _ = mock_graphiti.add_triplet.call_args.args
    assert edge.name == "CONTRADICTS"
```

**Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_claims_graph.py -v
```

Expected: ImportError — module does not exist.

**Step 3: Implement `backend/db/claims_graph.py`**

```python
import logging
from datetime import datetime, timezone

from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode

logger = logging.getLogger(__name__)

STANCE_TO_RELATION = {
    "supports": "SUPPORTS",
    "contradicts": "CONTRADICTS",
    "qualifies": "QUALIFIES",
}


async def add_claim_to_graph(
    graphiti,
    paper_id: str,
    paper_title: str,
    claim_text: str,
    claim_type: str,
    stance: str,
) -> str | None:
    """
    Add a claim proposition node and a stance edge from the paper to the graph.

    Returns the claim node UUID, or None if the operation failed.

    Uses Graphiti's add_triplet which handles:
    - name_embedding-based entity deduplication (same proposition → merged node)
    - fact_embedding on the edge for semantic search
    - Temporal edge management
    """
    relation = STANCE_TO_RELATION.get(stance, "SUPPORTS")
    now = datetime.now(timezone.utc)

    source_node = EntityNode(
        name=f"{paper_title} (paper:{paper_id})",
        labels=["Paper"],
        summary=f"Research paper: {paper_title}",
        attributes={"paper_id": paper_id},
        created_at=now,
        group_id="papers",
    )

    target_node = EntityNode(
        name=claim_text,
        labels=["Claim", claim_type],
        summary=claim_text,
        attributes={"claim_type": claim_type},
        created_at=now,
        group_id="claims",
    )

    edge = EntityEdge(
        name=relation,
        fact=f'Paper "{paper_title}" {relation.lower()} the claim: {claim_text}',
        source_node_uuid=source_node.uuid,
        target_node_uuid=target_node.uuid,
        created_at=now,
        group_id="claims",
        attributes={"paper_id": paper_id, "stance": stance, "claim_type": claim_type},
    )

    try:
        await graphiti.add_triplet(source_node, edge, target_node)
        return target_node.uuid
    except Exception as e:
        logger.error("Failed to add claim triplet for paper %s: %s", paper_id, e)
        return None
```

**Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_claims_graph.py -v
```

Expected: 3 PASS.

**Step 5: Commit**

```bash
git add backend/db/claims_graph.py backend/tests/test_claims_graph.py
git commit -m "feat: add_claim_to_graph via Graphiti add_triplet with stance edges"
```

---

## Task 5: Extraction Worker Job Type

**Files:**
- Modify: `backend/worker.py`
- Create: `backend/extraction.py`
- Modify: `backend/tests/test_verification.py` (add extraction job tests)

**Step 1: Write the failing test**

Add to `backend/tests/test_verification.py` (or create a new `test_extraction.py`):

```python
@pytest.mark.asyncio
async def test_enqueue_extraction_creates_job():
    from backend.worker import enqueue_extraction
    pool = await get_pool()

    # Insert a paper to reference
    async with pool.connection() as conn:
        result = await conn.execute(
            """INSERT INTO papers (title, hypothesis, methodology, findings, domain)
               VALUES ('Test', 'H', 'M', 'F', 'cs.AI') RETURNING id""",
        )
        row = await result.fetchone()
        paper_id = str(row[0])
        await conn.commit()

    await enqueue_extraction(paper_id)

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT job_type FROM jobs WHERE paper_id = %s AND job_type = 'extract_claims'",
            (paper_id,),
        )
        row = await result.fetchone()
    assert row is not None
    assert row[0] == "extract_claims"
```

**Step 2: Run test to verify it fails**

```bash
pixi run pytest backend/tests/test_verification.py::test_enqueue_extraction_creates_job -v
```

Expected: ImportError — `enqueue_extraction` does not exist.

**Step 3: Add `enqueue_extraction` to `backend/worker.py`**

Add after the existing `enqueue` function:

```python
async def enqueue_extraction(paper_id: str) -> None:
    """Insert a pending claim extraction job for paper_id."""
    pool = await get_pool()
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO jobs (paper_id, job_type, status) VALUES (%s, 'extract_claims', 'pending')",
            (paper_id,),
        )
        await conn.commit()
```

Then update `_claim_job` to return both paper_id and job_type:

```python
async def _claim_job() -> tuple[str, str] | None:
    """
    Atomically claim one pending job. Returns (paper_id, job_type) or None.
    """
    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            """
            UPDATE jobs
            SET status = 'running', updated_at = NOW()
            WHERE id = (
                SELECT id FROM jobs
                WHERE status = 'pending'
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING paper_id, job_type
            """,
        )
        row = await result.fetchone()
        await conn.commit()
    return (str(row[0]), row[1]) if row else None
```

Update `_worker_loop` to route by job type:

```python
async def _worker_loop(semaphore: asyncio.Semaphore) -> None:
    while True:
        try:
            claimed = await _claim_job()
            if claimed:
                paper_id, job_type = claimed
                async with semaphore:
                    if job_type == "extract_claims":
                        from backend.extraction import run_extraction
                        await run_extraction(paper_id)
                    else:
                        await run_verification(paper_id)
            else:
                await asyncio.sleep(settings.verification_poll_interval)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Worker loop error: {e}")
            await asyncio.sleep(settings.verification_poll_interval)
```

**Step 4: Create `backend/extraction.py`**

```python
"""
Claim extraction runner.

Pulls a paper from PostgreSQL, runs ClaimExtractorAgent, writes claim nodes
to Graphiti via add_triplet, and persists claims to the claims table.
"""
import logging

from backend.agents.claim_extractor import ClaimExtractorAgent
from backend.db.claims_graph import add_claim_to_graph
from backend.db.graphiti_client import get_graphiti
from backend.db.postgres import get_pool
from backend.scoring.confidence import get_initial_confidence_for_claim

logger = logging.getLogger(__name__)


async def run_extraction(paper_id: str) -> None:
    """Extract claims from a paper and persist them."""
    pool = await get_pool()

    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT title, hypothesis, methodology, findings, domain FROM papers WHERE id = %s",
            (paper_id,),
        )
        row = await result.fetchone()

    if row is None:
        logger.error("Paper %s not found for extraction", paper_id)
        return

    title, hypothesis, methodology, findings, domain = row

    agent = ClaimExtractorAgent()
    try:
        claims = await agent.run(
            paper_id=paper_id,
            title=title,
            hypothesis=hypothesis,
            methodology=methodology,
            findings=findings,
            domain=domain,
        )
    except Exception as e:
        logger.error("Claim extraction failed for paper %s: %s", paper_id, e)
        return

    if not claims:
        logger.info("No claims extracted from paper %s", paper_id)
        _mark_extracted(pool, paper_id)
        return

    graphiti = await get_graphiti()

    for claim in claims:
        graphiti_uuid = await add_claim_to_graph(
            graphiti=graphiti,
            paper_id=paper_id,
            paper_title=title,
            claim_text=claim["text"],
            claim_type=claim["type"],
            stance=claim["stance"],
        )

        initial_score = get_initial_confidence_for_claim(claim["type"])

        async with pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO claims (paper_id, text, claim_type, confidence_score, graphiti_node_uuid)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (paper_id, claim["text"], claim["type"], initial_score, graphiti_uuid),
            )
            await conn.commit()

    await _mark_extracted(pool, paper_id)
    logger.info("Extracted %d claims from paper %s", len(claims), paper_id)


async def _mark_extracted(pool, paper_id: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE papers SET claims_extracted = TRUE WHERE id = %s", (paper_id,)
        )
        await conn.commit()
```

**Step 5: Run test to verify it passes**

```bash
pixi run pytest backend/tests/test_verification.py::test_enqueue_extraction_creates_job -v
```

Expected: PASS.

**Step 6: Commit**

```bash
git add backend/worker.py backend/extraction.py
git commit -m "feat: extract_claims job type, extraction runner, claim persistence"
```

---

## Task 6: Wire POST /papers to Enqueue Extraction

**Files:**
- Modify: `backend/api/papers.py`
- Modify: `backend/tests/test_api.py`

**Step 1: Write the failing test**

Add to `backend/tests/test_api.py`:

```python
@pytest.mark.asyncio
async def test_submit_paper_enqueues_extraction_job(client):
    response = client.post("/papers", json={
        "title": "Test Paper",
        "hypothesis": "X causes Y",
        "methodology": "RCT",
        "findings": "X significantly causes Y (p<0.01)",
        "domain": "cs.AI",
    })
    assert response.status_code == 201
    paper_id = response.json()["id"]

    pool = await get_pool()
    async with pool.connection() as conn:
        result = await conn.execute(
            "SELECT job_type FROM jobs WHERE paper_id = %s AND job_type = 'extract_claims'",
            (paper_id,),
        )
        row = await result.fetchone()
    assert row is not None
```

**Step 2: Run test to verify it fails**

```bash
pixi run pytest backend/tests/test_api.py::test_submit_paper_enqueues_extraction_job -v
```

Expected: FAIL — no `extract_claims` job created.

**Step 3: Update `backend/api/papers.py`**

In `submit_paper`, after the existing `await enqueue(paper_id)` line, add:

```python
    from backend.worker import enqueue_extraction
    await enqueue_extraction(paper_id)
```

**Step 4: Run test to verify it passes**

```bash
pixi run pytest backend/tests/test_api.py::test_submit_paper_enqueues_extraction_job -v
```

Expected: PASS.

**Step 5: Run full test suite**

```bash
pixi run pytest backend/tests/ -v --ignore=backend/tests/test_connections.py
```

Expected: all existing tests still pass.

**Step 6: Commit**

```bash
git add backend/api/papers.py backend/tests/test_api.py
git commit -m "feat: enqueue extract_claims job on paper submission"
```

---

## Task 7: Claims API Endpoints

**Files:**
- Create: `backend/api/claims.py`
- Modify: `backend/main.py`
- Modify: `backend/tests/test_api.py`

**Step 1: Write the failing tests**

Add to `backend/tests/test_api.py`:

```python
@pytest.mark.asyncio
async def test_list_claims_empty(client):
    response = client.get("/claims")
    assert response.status_code == 200
    data = response.json()
    assert "items" in data
    assert "total" in data


@pytest.mark.asyncio
async def test_get_claim_not_found(client):
    response = client.get("/claims/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_submit_bare_claim(client):
    response = client.post("/claims", json={
        "text": "Attention is all you need for sequence modelling",
        "claim_type": "conceptual",
        "domain": "cs.AI",
    })
    assert response.status_code == 201
    data = response.json()
    assert data["text"] == "Attention is all you need for sequence modelling"
    assert data["confidence_score"] == 0.2
    assert data["status"] == "preliminary"


@pytest.mark.asyncio
async def test_submit_bare_claim_invalid_type(client):
    response = client.post("/claims", json={
        "text": "Some claim",
        "claim_type": "invalid",
        "domain": "cs.AI",
    })
    assert response.status_code == 422
```

**Step 2: Run tests to verify they fail**

```bash
pixi run pytest backend/tests/test_api.py::test_list_claims_empty \
  backend/tests/test_api.py::test_get_claim_not_found \
  backend/tests/test_api.py::test_submit_bare_claim -v
```

Expected: 404 — router not registered.

**Step 3: Create `backend/api/claims.py`**

```python
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.db.postgres import get_conn, get_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/claims", tags=["claims"])

# TODO: auth — contributor role for submit, viewer for read

_VALID_TYPES = {"empirical", "methodological", "conceptual", "boundary"}

# Bare claim (no paper) starts at lower confidence than paper-extracted claims
_BARE_CLAIM_CONFIDENCE = 0.2


class ClaimSubmission(BaseModel):
    text: str
    claim_type: str
    domain: str


class ClaimResponse(BaseModel):
    id: str
    paper_id: Optional[str]
    text: str
    claim_type: str
    confidence_score: float
    status: str
    graphiti_node_uuid: Optional[str]


class ClaimListResponse(BaseModel):
    items: list[ClaimResponse]
    total: int
    limit: int
    offset: int


def _row_to_claim(row) -> ClaimResponse:
    return ClaimResponse(
        id=str(row[0]),
        paper_id=str(row[1]) if row[1] else None,
        text=row[2],
        claim_type=row[3],
        confidence_score=row[4],
        status=row[5],
        graphiti_node_uuid=row[6],
    )


@router.get("", response_model=ClaimListResponse)
async def list_claims(
    claim_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    min_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    max_score: Optional[float] = Query(None, ge=0.0, le=1.0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    filters = []
    params: list = []

    if claim_type:
        filters.append("claim_type = %s")
        params.append(claim_type)
    if status:
        filters.append("status = %s")
        params.append(status)
    if min_score is not None:
        filters.append("confidence_score >= %s")
        params.append(min_score)
    if max_score is not None:
        filters.append("confidence_score <= %s")
        params.append(max_score)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""

    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            count_result = await conn.execute(
                f"SELECT COUNT(*) FROM claims {where}", params
            )
            total = (await count_result.fetchone())[0]

            rows_result = await conn.execute(
                f"""
                SELECT id, paper_id, text, claim_type, confidence_score, status, graphiti_node_uuid
                FROM claims {where}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            )
            rows = await rows_result.fetchall()
    except Exception as e:
        logger.error("Failed to list claims: %s", e)
        raise HTTPException(status_code=500, detail="Failed to fetch claims")

    return ClaimListResponse(
        items=[_row_to_claim(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{claim_id}", response_model=ClaimResponse)
async def get_claim(claim_id: str):
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            result = await conn.execute(
                """
                SELECT id, paper_id, text, claim_type, confidence_score, status, graphiti_node_uuid
                FROM claims WHERE id = %s
                """,
                (claim_id,),
            )
            row = await result.fetchone()
    except Exception as e:
        logger.error("Failed to fetch claim %s: %s", claim_id, e)
        raise HTTPException(status_code=500, detail="Failed to fetch claim")

    if row is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    return _row_to_claim(row)


@router.post("", status_code=201, response_model=ClaimResponse)
async def submit_bare_claim(claim: ClaimSubmission):
    """
    Submit a standalone claim with no associated paper.
    Used by humans or agents contributing a claim directly.
    Starts at lower confidence (0.2) than paper-extracted claims.
    """
    if claim.claim_type not in _VALID_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"claim_type must be one of: {', '.join(sorted(_VALID_TYPES))}",
        )

    try:
        async for conn in get_conn():
            result = await conn.execute(
                """
                INSERT INTO claims (text, claim_type, confidence_score)
                VALUES (%s, %s, %s)
                RETURNING id, paper_id, text, claim_type, confidence_score, status, graphiti_node_uuid
                """,
                (claim.text, claim.claim_type, _BARE_CLAIM_CONFIDENCE),
            )
            row = await result.fetchone()
            await conn.commit()
    except Exception as e:
        logger.error("Failed to insert bare claim: %s", e)
        raise HTTPException(status_code=500, detail="Failed to store claim")

    return _row_to_claim(row)
```

**Step 4: Register router in `backend/main.py`**

Find the existing router imports and add:

```python
from backend.api.claims import router as claims_router
```

And register:

```python
app.include_router(claims_router)
```

**Step 5: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_api.py::test_list_claims_empty \
  backend/tests/test_api.py::test_get_claim_not_found \
  backend/tests/test_api.py::test_submit_bare_claim \
  backend/tests/test_api.py::test_submit_bare_claim_invalid_type -v
```

Expected: 4 PASS.

**Step 6: Commit**

```bash
git add backend/api/claims.py backend/main.py backend/tests/test_api.py
git commit -m "feat: GET /claims, GET /claims/{id}, POST /claims endpoints"
```

---

## Task 8: Update Query Endpoint for Claim-Ranked Results

**Files:**
- Modify: `backend/api/query.py`
- Modify: `backend/tests/test_query.py`

**Step 1: Write the failing test**

Add to `backend/tests/test_query.py`:

```python
def test_query_response_includes_claim_scores(client):
    """Query response includes ranked_claims list with confidence scores."""
    response = client.post("/query", json={"query": "transformer attention complexity"})
    assert response.status_code == 200
    data = response.json()
    assert "ranked_claims" in data
    assert isinstance(data["ranked_claims"], list)
```

**Step 2: Run test to verify it fails**

```bash
pixi run pytest backend/tests/test_query.py::test_query_response_includes_claim_scores -v
```

Expected: FAIL — `ranked_claims` not in response.

**Step 3: Update `backend/api/query.py`**

```python
import logging
import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from litellm import acompletion
from pydantic import BaseModel

from backend.config import settings
from backend.constants import QUERY_DEFAULT_LIMIT
from backend.db.graphiti_client import get_graphiti
from backend.scoring.ranking import rank_claim

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["query"])

os.environ.setdefault("GROQ_API_KEY", settings.groq_api_key)


class QueryRequest(BaseModel):
    query: str
    limit: int = QUERY_DEFAULT_LIMIT


class RankedClaim(BaseModel):
    fact: str
    rank_score: float
    confidence: float


class QueryResponse(BaseModel):
    query: str
    answer: str
    sources: list[str]
    ranked_claims: list[RankedClaim]


@router.post("", response_model=QueryResponse)
async def query_papers(request: QueryRequest):
    try:
        g = await get_graphiti()
        results = await g.search(
            query=request.query,
            group_ids=["papers", "claims"],
            num_results=request.limit,
        )
    except Exception as e:
        logger.error(f"Graphiti search failed: {e}")
        raise HTTPException(status_code=503, detail="Search unavailable")

    if not results:
        return QueryResponse(
            query=request.query,
            answer="No relevant research found.",
            sources=[],
            ranked_claims=[],
        )

    now = datetime.now(timezone.utc)

    ranked = []
    for edge in results:
        # Graphiti returns relevance as a score attribute if available, default 1.0
        relevance = getattr(edge, "score", 1.0) or 1.0
        # Claims in PostgreSQL have confidence scores; edges from Graphiti don't
        # directly carry it — use 0.5 as default until claim lookup is wired.
        # TODO: look up claim confidence from PostgreSQL by graphiti_node_uuid.
        confidence = getattr(edge, "confidence", 0.5) or 0.5
        created_at = getattr(edge, "created_at", now) or now

        rank_score = rank_claim(confidence, relevance, created_at)
        ranked.append((edge, rank_score, confidence))

    ranked.sort(key=lambda x: x[1], reverse=True)

    context_parts = []
    ranked_claims = []
    sources = []

    for edge, rank_score, confidence in ranked:
        fact = getattr(edge, "fact", "") or ""
        if fact:
            context_parts.append(
                f"- [confidence: {confidence:.2f}] {fact}"
            )
            ranked_claims.append(RankedClaim(
                fact=fact,
                rank_score=round(rank_score, 4),
                confidence=round(confidence, 4),
            ))
        name = getattr(edge, "name", "") or ""
        if name:
            sources.append(name)

    context = "\n".join(context_parts)

    try:
        response = await acompletion(
            model=settings.llm_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a research assistant. Answer questions using only the "
                        "provided claims from the knowledge graph. Each claim includes a "
                        "confidence score — reflect uncertainty where confidence is low. "
                        "Be concise and accurate."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Claims:\n{context}\n\nQuestion: {request.query}",
                },
            ],
        )
        answer = response.choices[0].message.content
    except Exception as e:
        logger.error(f"LLM synthesis failed: {e}")
        raise HTTPException(status_code=503, detail="LLM synthesis unavailable")

    return QueryResponse(
        query=request.query,
        answer=answer,
        sources=list(dict.fromkeys(sources)),
        ranked_claims=ranked_claims,
    )
```

**Step 4: Run tests to verify they pass**

```bash
pixi run pytest backend/tests/test_query.py -v
```

Expected: all pass including new test.

**Step 5: Run full test suite**

```bash
pixi run pytest backend/tests/ -v --ignore=backend/tests/test_connections.py
```

Expected: all pass.

**Step 6: Commit**

```bash
git add backend/api/query.py backend/tests/test_query.py
git commit -m "feat: query returns ranked_claims sorted by confidence*relevance*recency"
```

---

## Final: Update PLAN.md

Mark M2.5 tasks complete in `docs/PLAN.md` as each task ships. After all 8 tasks:

```bash
git add docs/PLAN.md
git commit -m "docs: mark M2.5 Claims Platform complete"
```
