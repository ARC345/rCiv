# Confidence Scoring Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the `NotImplementedError` confidence stub with a real Bayesian-Beta model that derives each claim's `[0,1]` confidence (and epistemic tags) from its current sources + graph edges.

**Architecture:** A pure scoring core (`score_from_evidence`) and a pure tag function (`derive_tags`) with no I/O, a new graph primitive (`count_stance_edges`) that counts inbound SUPPORTS/CONTRADICTS edges, and an async orchestrator (`recompute_claim_confidence`) that gathers evidence from Postgres + Neo4j and writes the score + tags in one UPDATE. Recompute is called as a follow-on write at resolve time. No cross-store transaction is introduced; correctness rests on the recompute being idempotent and derived.

**Tech Stack:** Python 3.12, FastAPI, psycopg3 (async, via pool), Graphiti/Neo4j, pytest (asyncio auto mode), pixi.

**Spec:** `docs/superpowers/specs/2026-06-23-confidence-scoring-design.md`

**Conventions for this repo:**
- All Python runs through pixi: `pixi run pytest ...`, never bare `python`/`pytest`.
- Tests live in `backend/tests/`. pytest is configured for `asyncio_mode=auto`, so `async def test_*` needs no decorator.
- Integration tests that need the live stack guard with a skip and are marked `@pytest.mark.integration`. The platform stack (Neo4j on :7687, host Postgres, `pixi run dev`) is currently up; bring it up again if not (see the spec's M3 sibling notes).
- Pre-commit hooks auto-run `ruff format` + `ruff check`; keep lines ≤ ~100 cols.

---

## File Structure

- **Modify** `backend/constants.py` — add κ + weight constants.
- **Modify** `backend/scoring/confidence.py` — add `SourceRef`, `ReviewVerdict`, `score_from_evidence`, `derive_tags`, `recompute_claim_confidence`; delete `update_claim_confidence`. Keep `get_initial_confidence_for_claim`.
- **Modify** `backend/db/claims_graph.py` — add `count_stance_edges`.
- **Modify** `backend/resolve.py` — call `recompute_claim_confidence` for the incoming claim + each peer after edges are written.
- **Modify** `backend/tests/test_scoring.py` — drop the deleted-function test; add `score_from_evidence` + `derive_tags` unit tests.
- **Create** `backend/tests/test_count_stance_edges.py` — graph-primitive integration test.
- **Create** `backend/tests/test_confidence_recompute.py` — orchestrator + end-to-end integration test.

---

## Chunk 1: Pure core + tags

### Task 1: Scoring constants

**Files:**
- Modify: `backend/constants.py`

- [ ] **Step 1: Add constants** (below the existing `VERIFIED_THRESHOLD` / `DISPUTED_THRESHOLD` block, reusing those for tags — do NOT add parallel threshold names)

```python
# Confidence model (Bayesian Beta — see scoring/confidence.py)
CONF_PRIOR_STRENGTH = 4.0          # κ: weight of the type prior vs. evidence
CONF_W_AUTHORITY = {               # source_type -> evidence weight
    "arxiv": 1.0,
    "doi": 1.0,
    "url": 0.6,
    "agent": 0.4,
}
CONF_W_AUTHORITY_DEFAULT = 0.4     # unknown/future source_type -> lowest tier
CONF_W_SUPPORT = 0.5               # one supporting claim
CONF_W_CONTRADICT = 0.5           # one contradicting claim
CONF_W_REVIEW = 3.0                # one reviewer verdict
```

- [ ] **Step 2: Commit**

```bash
git add backend/constants.py
git commit -m "feat(confidence): add Beta-model scoring constants"
```

---

### Task 2: Value objects + `score_from_evidence` (pure core)

**Files:**
- Modify: `backend/scoring/confidence.py`
- Test: `backend/tests/test_scoring.py`

- [ ] **Step 1: Rewrite the test file** (removes the obsolete `update_claim_confidence` import + `test_update_raises_not_implemented`, which would otherwise be a collection-time `ImportError`; keeps `test_initial_confidence`; adds the core tests)

```python
import pytest

from backend.scoring.confidence import (
    get_initial_confidence_for_claim,
    score_from_evidence,
    SourceRef,
    ReviewVerdict,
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
    dup = score_from_evidence(
        0.3, [_arxiv(1), SourceRef("s1", "arxiv")], 0, 0, []
    )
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pixi run pytest backend/tests/test_scoring.py -v`
Expected: collection or assertion FAIL — `ImportError: cannot import name 'score_from_evidence'` (the new symbols don't exist yet).

- [ ] **Step 3: Implement value objects + `score_from_evidence`, delete `update_claim_confidence`**

In `backend/scoring/confidence.py`, keep `get_initial_confidence_for_claim` as-is, **delete** `update_claim_confidence` entirely, and add:

```python
from dataclasses import dataclass
from typing import Literal

from backend.constants import (
    CONF_PRIOR_STRENGTH,
    CONF_W_AUTHORITY,
    CONF_W_AUTHORITY_DEFAULT,
    CONF_W_SUPPORT,
    CONF_W_CONTRADICT,
    CONF_W_REVIEW,
)


@dataclass(frozen=True)
class SourceRef:
    """One source backing a claim. `source_id` is the self-corroboration dedup key;
    `source_type` drives the authority weight."""
    source_id: str
    source_type: str


@dataclass(frozen=True)
class ReviewVerdict:
    """A reviewer agent's verdict (M4 slot). Empty list until M4 wires it in."""
    polarity: Literal["positive", "negative"]


def score_from_evidence(
    prior: float,
    direct_sources: list[SourceRef],
    supporting: int,
    contradicting: int,
    reviews: list[ReviewVerdict],
) -> float:
    """Posterior mean of a Beta distribution seeded by the type prior and updated
    with weighted pseudo-counts. Pure, no I/O. Returns confidence in [0, 1]."""
    alpha = prior * CONF_PRIOR_STRENGTH
    beta = (1.0 - prior) * CONF_PRIOR_STRENGTH

    seen: set[str] = set()
    for s in direct_sources:
        w = CONF_W_AUTHORITY.get(s.source_type, CONF_W_AUTHORITY_DEFAULT)
        if s.source_id in seen:
            w *= 0.5  # repeat of the same source — no full self-corroboration
        else:
            seen.add(s.source_id)
        alpha += w

    alpha += supporting * CONF_W_SUPPORT
    beta += contradicting * CONF_W_CONTRADICT

    for r in reviews:
        if r.polarity == "positive":
            alpha += CONF_W_REVIEW
        else:
            beta += CONF_W_REVIEW

    assert alpha + beta > 0  # κ > 0 guarantees this
    return alpha / (alpha + beta)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pixi run pytest backend/tests/test_scoring.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/scoring/confidence.py backend/tests/test_scoring.py
git commit -m "feat(confidence): pure score_from_evidence core + value objects; drop stub"
```

---

### Task 3: `derive_tags` (pure)

**Files:**
- Modify: `backend/scoring/confidence.py`
- Test: `backend/tests/test_scoring.py`

- [ ] **Step 1: Add failing tests** (append to `backend/tests/test_scoring.py`)

```python
from backend.scoring.confidence import derive_tags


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
```

- [ ] **Step 2: Run to verify fail**

Run: `pixi run pytest backend/tests/test_scoring.py -k tag -v`
Expected: FAIL — `cannot import name 'derive_tags'`.

- [ ] **Step 3: Implement `derive_tags`** (add to `backend/scoring/confidence.py`)

```python
from backend.constants import VERIFIED_THRESHOLD, DISPUTED_THRESHOLD

_SCORE_BANDS = ("verified", "preliminary", "disputed")


def derive_tags(score: float, has_contradicts: bool, existing_tags: list[str]) -> list[str]:
    """Recompute the score-band tag and the conflicting flag, preserving all other
    tags (e.g. constitutional, legacy). Owns exactly two slots."""
    tags = [t for t in existing_tags if t not in _SCORE_BANDS and t != "conflicting"]
    if score >= VERIFIED_THRESHOLD:
        tags.append("verified")
    elif score <= DISPUTED_THRESHOLD:
        tags.append("disputed")
    else:
        tags.append("preliminary")
    if has_contradicts:
        tags.append("conflicting")
    return tags
```

- [ ] **Step 4: Run to verify pass**

Run: `pixi run pytest backend/tests/test_scoring.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/scoring/confidence.py backend/tests/test_scoring.py
git commit -m "feat(confidence): derive_tags from score + contradiction flag"
```

---

## Chunk 2: Graph primitive, orchestrator, wiring

### Task 4: `count_stance_edges` graph primitive

Entity edges are stored in Neo4j as `(:Entity)-[e:RELATES_TO {name}]->(:Entity)` where `e.name` is the relation (`SUPPORTS` / `CONTRADICTS` / `SUPERSEDES` / `CITES`). The scored claim is the **target** of inbound stance edges. `graphiti.driver.execute_query(cypher, **params)` returns a neo4j `EagerResult` with `.records`.

**Files:**
- Modify: `backend/db/claims_graph.py`
- Test: `backend/tests/test_count_stance_edges.py` (create)

- [ ] **Step 1: Write the failing integration test**

```python
import pytest

from backend.db.claims_graph import add_claim_node, add_stance_edge, count_stance_edges
from backend.db.graphiti_client import get_graphiti

pytestmark = pytest.mark.integration


async def _graph_up(graphiti) -> bool:
    try:
        await graphiti.driver.execute_query("RETURN 1")
        return True
    except Exception:
        return False


async def test_counts_inbound_supports_and_contradicts_only():
    graphiti = await get_graphiti()
    if not await _graph_up(graphiti):
        pytest.skip("neo4j not running")

    # target X plus three peers pointing at it
    x = await add_claim_node(graphiti, "X target", "empirical", "cse-x", 0.4)
    a = await add_claim_node(graphiti, "A supports X", "empirical", "cse-a", 0.4)
    b = await add_claim_node(graphiti, "B contradicts X", "empirical", "cse-b", 0.4)
    c = await add_claim_node(graphiti, "C supersedes X", "empirical", "cse-c", 0.4)
    assert all([x, a, b, c])

    assert await add_stance_edge(graphiti, a, x, "supports", fact="A supports X")
    assert await add_stance_edge(graphiti, b, x, "contradicts", fact="B contradicts X")
    assert await add_stance_edge(graphiti, c, x, "supersedes", fact="C supersedes X")

    supporting, contradicting = await count_stance_edges(graphiti, x)
    assert supporting == 1
    assert contradicting == 1  # SUPERSEDES is excluded
```

- [ ] **Step 2: Run to verify fail**

Run: `pixi run pytest backend/tests/test_count_stance_edges.py -v -m integration`
Expected: FAIL — `cannot import name 'count_stance_edges'` (or SKIP if neo4j is down — bring the stack up first so it actually runs).

- [ ] **Step 3: Implement `count_stance_edges`** (add to `backend/db/claims_graph.py`)

```python
async def count_stance_edges(graphiti, node_uuid: str) -> tuple[int, int]:
    """Return (supporting, contradicting): counts of INBOUND SUPPORTS / CONTRADICTS
    edges on the claim node. SUPERSEDES / CITES are excluded — not confidence evidence."""
    query = """
    MATCH (c:Entity)-[e:RELATES_TO]->(x:Entity {uuid: $uuid})
    WHERE e.name IN ['SUPPORTS', 'CONTRADICTS']
    RETURN e.name AS name, count(*) AS n
    """
    result = await graphiti.driver.execute_query(query, uuid=node_uuid)
    supporting = contradicting = 0
    for record in result.records:
        if record["name"] == "SUPPORTS":
            supporting = record["n"]
        elif record["name"] == "CONTRADICTS":
            contradicting = record["n"]
    return supporting, contradicting
```

> If `result.records` raises (driver returns a bare list/tuple in this version), fall back to unpacking `records, _, _ = result`. Confirm by running the test against the live Neo4j.

- [ ] **Step 4: Run to verify pass**

Run: `pixi run pytest backend/tests/test_count_stance_edges.py -v -m integration`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/db/claims_graph.py backend/tests/test_count_stance_edges.py
git commit -m "feat(confidence): count_stance_edges graph primitive (inbound SUPPORTS/CONTRADICTS)"
```

---

### Task 4b: Extract `ResolveInfraError` to a shared module (breaks the import cycle)

The orchestrator (Task 5) must raise `ResolveInfraError`, but that class lives in `backend/resolve.py`, and Task 6 makes `resolve.py` import from `confidence.py`. Importing `ResolveInfraError` from `resolve.py` into `confidence.py` is therefore a **guaranteed circular import** (verified: `resolve.py` imports nothing from `backend.scoring` today, and `worker.py` does `from backend.resolve import run_resolve` at startup, triggering the partially-initialized-module error). Move the class to a dependency-free module first.

**Files:**
- Create: `backend/errors.py`
- Modify: `backend/resolve.py` (delete the class, import it instead)

- [ ] **Step 1: Create `backend/errors.py`**

```python
class ResolveInfraError(Exception):
    """Infrastructure (graph / embedder / db) unavailable mid-resolve. The worker marks
    the job failed rather than silently completing. Shared by resolve + scoring to avoid
    a circular import."""
```

- [ ] **Step 2: Update `backend/resolve.py`** — delete the `class ResolveInfraError(Exception): ...` definition at line ~25 and add to the imports block:

```python
from backend.errors import ResolveInfraError
```

(Its two raise-sites at ~line 113 and ~207 are unchanged; nothing outside `resolve.py` imports the name, so no other call-sites need touching.)

- [ ] **Step 3: Run the existing resolve/worker tests to verify the move is clean**

Run: `pixi run pytest backend/tests/ -k "resolve or worker" -v`
Expected: no new failures (this is a pure move — existing behavior unchanged).

- [ ] **Step 4: Commit**

```bash
git add backend/errors.py backend/resolve.py
git commit -m "refactor: extract ResolveInfraError to backend/errors.py (shared, no cycle)"
```

---

### Task 5: `recompute_claim_confidence` orchestrator

Gathers evidence and writes score + tags in one UPDATE. Reads the claim's `graphiti_node_uuid`, `claim_type`, `tags` from the row; builds `SourceRef`s from `claim_sources` joined to `sources`; counts edges via `count_stance_edges`; `reviews=[]` (M4 slot). Raises `ResolveInfraError` if the graph read fails — **before** any write.

**Files:**
- Modify: `backend/scoring/confidence.py`
- Test: `backend/tests/test_confidence_recompute.py` (create)

- [ ] **Step 1: Write the failing integration test**

```python
import pytest

from backend.db.postgres import get_pool
from backend.db.graphiti_client import get_graphiti
from backend.db.claims_graph import add_claim_node, add_stance_edge
from backend.scoring.confidence import recompute_claim_confidence

pytestmark = pytest.mark.integration


async def _stack_up(pool, graphiti) -> bool:
    try:
        async with pool.connection() as conn:
            await conn.execute("SELECT 1")
        await graphiti.driver.execute_query("RETURN 1")
        return True
    except Exception:
        return False


async def _insert_claim(conn, text, ctype, node_uuid, tags=None):
    tags = tags if tags is not None else ["preliminary"]
    row = await (
        await conn.execute(
            "INSERT INTO claims (text, claim_type, confidence, tags, status, graphiti_node_uuid) "
            "VALUES (%s,%s,0.4,%s,'resolved',%s) RETURNING id",
            (text, ctype, tags, node_uuid),
        )
    ).fetchone()
    return str(row[0])


async def _add_source(conn, claim_id, url, stype):
    src = await (
        await conn.execute(
            "INSERT INTO sources (url, source_type) VALUES (%s,%s) "
            "ON CONFLICT (url) DO UPDATE SET url=EXCLUDED.url RETURNING id",
            (url, stype),
        )
    ).fetchone()
    await conn.execute(
        "INSERT INTO claim_sources (claim_id, source_id, submitted_text) VALUES (%s,%s,%s) "
        "ON CONFLICT DO NOTHING",
        (claim_id, str(src[0]), "txt"),
    )


async def test_recompute_writes_score_and_tags():
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    node = await add_claim_node(graphiti, "recompute target", "empirical", "rc-x", 0.4)
    async with pool.connection() as conn:
        cid = await _insert_claim(conn, "recompute target", "empirical", node)
        await _add_source(conn, cid, f"http://arxiv/{cid}", "arxiv")
        await conn.commit()

    score = await recompute_claim_confidence(cid, pool, graphiti)
    assert score == pytest.approx(0.44)  # empirical prior + 1 arxiv source

    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT confidence, tags FROM claims WHERE id=%s", (cid,))
        ).fetchone()
    assert row[0] == pytest.approx(0.44)
    assert "preliminary" in row[1] and "conflicting" not in row[1]
```

- [ ] **Step 2: Run to verify fail**

Run: `pixi run pytest backend/tests/test_confidence_recompute.py -v -m integration`
Expected: FAIL — `cannot import name 'recompute_claim_confidence'`.

- [ ] **Step 3: Implement the orchestrator** (add to `backend/scoring/confidence.py`)

```python
from backend.db.claims_graph import count_stance_edges
from backend.errors import ResolveInfraError  # shared module — see Task 4b


async def recompute_claim_confidence(claim_id: str, pool, graphiti) -> float:
    """Derive confidence + tags for one claim from its current evidence and persist them
    in a single UPDATE. Idempotent. Raises ResolveInfraError if the graph read fails."""
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT claim_type, tags, graphiti_node_uuid FROM claims WHERE id=%s",
                (claim_id,),
            )
        ).fetchone()
        if row is None:
            raise ValueError(f"recompute: claim {claim_id} not found")
        claim_type, tags, node_uuid = row[0], list(row[1]), row[2]

        src_rows = await (
            await conn.execute(
                "SELECT s.id, s.source_type FROM claim_sources cs "
                "JOIN sources s ON s.id = cs.source_id WHERE cs.claim_id=%s",
                (claim_id,),
            )
        ).fetchall()

        sources = [SourceRef(str(r[0]), r[1]) for r in src_rows]

        try:
            supporting, contradicting = (0, 0)
            if node_uuid:
                supporting, contradicting = await count_stance_edges(graphiti, node_uuid)
        except Exception as e:
            raise ResolveInfraError(
                f"recompute: graph unavailable for {claim_id}: {e}"
            ) from e

        prior = get_initial_confidence_for_claim(claim_type)
        score = score_from_evidence(prior, sources, supporting, contradicting, reviews=[])
        new_tags = derive_tags(score, contradicting > 0, tags)

        await conn.execute(
            "UPDATE claims SET confidence=%s, tags=%s, updated_at=NOW() WHERE id=%s",
            (score, new_tags, claim_id),
        )
        await conn.commit()
    return score
```

> **Cycle already handled:** `ResolveInfraError` was moved to `backend/errors.py` in Task 4b, so this top-level import does not create a cycle. Do not import it from `backend.resolve`.

- [ ] **Step 4: Run to verify pass**

Run: `pixi run pytest backend/tests/test_confidence_recompute.py -v -m integration`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/scoring/confidence.py backend/tests/test_confidence_recompute.py
git commit -m "feat(confidence): recompute_claim_confidence orchestrator (derive + persist)"
```

---

### Task 6: Wire recompute into the resolve flow

After the canonical node is created and the SUPPORTS/CONTRADICTS edges are written, recompute the **incoming** claim and each **peer** it pointed at. Peers are known by `cand_claim_id` in the `verdicts` loop (`backend/resolve.py`, the "inferred SUPPORTS / CONTRADICTS edges" block ~lines 230-252).

**Files:**
- Modify: `backend/resolve.py`
- Test: `backend/tests/test_confidence_recompute.py` (extend with the spec's end-to-end case)

- [ ] **Step 1: Add the failing end-to-end test** (append to `backend/tests/test_confidence_recompute.py`)

```python
async def test_supporting_claim_raises_confidence_and_tags(monkeypatch):
    """Spec end-to-end: a second independent claim that SUPPORTS the first raises its
    confidence; a CONTRADICTS peer gets the conflicting tag. Exercised through
    recompute called at resolve time."""
    pool = await get_pool()
    graphiti = await get_graphiti()
    if not await _stack_up(pool, graphiti):
        pytest.skip("stack not up")

    # X has node + 3 independent arxiv sources -> recompute -> 0.60, preliminary
    node = await add_claim_node(graphiti, "edge target", "empirical", "e2e-x", 0.4)
    async with pool.connection() as conn:
        cid = await _insert_claim(conn, "edge target", "empirical", node)
        for i in range(3):
            await _add_source(conn, cid, f"http://arxiv/e2e/{cid}/{i}", "arxiv")
        await conn.commit()
    assert await recompute_claim_confidence(cid, pool, graphiti) == pytest.approx(0.60)

    # a peer that CONTRADICTS X -> after edge + recompute, X is conflicting + lower
    peer = await add_claim_node(graphiti, "edge peer", "empirical", "e2e-p", 0.4)
    assert await add_stance_edge(graphiti, peer, node, "contradicts", fact="p contradicts x")
    score = await recompute_claim_confidence(cid, pool, graphiti)
    assert score < 0.60
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT tags FROM claims WHERE id=%s", (cid,))
        ).fetchone()
    assert "conflicting" in row[0]
```

- [ ] **Step 2: Run the new test (regression guard — note it is NOT a red→green gate for the wiring)**

Run: `pixi run pytest backend/tests/test_confidence_recompute.py -v -m integration`
Expected: PASS. Be explicit about why: this test calls `recompute_claim_confidence` **directly**, so it already passes from Task 5 and does not fail-then-pass on the Step 3 wiring. The wiring in Step 3 (making recompute fire automatically inside `run_resolve`) is therefore **not** covered by a dedicated failing test here — it is verified by the full end-to-end resolve path in Step 4's suite run and by reading the call-site. If you want a true red→green gate for the wiring, add an assertion that submits a claim through `POST /claims` + runs the worker and checks the stored confidence changed; that is heavier and optional. Proceed to wire the call-sites.

- [ ] **Step 3: Wire `recompute_claim_confidence` into `run_resolve`**

In `backend/resolve.py`:

a) Import at top: `from backend.scoring.confidence import recompute_claim_confidence`.

b) After the `for cand_claim_id, cand_uuid, stance, cand_text, _cand_type in verdicts:` loop completes (i.e. all edges written), add — using the `pool` and `graphiti` already in scope:

```python
    # derive confidence + tags now that all edges for this claim are written
    await recompute_claim_confidence(claim_id, pool, graphiti)
    recomputed_peers: set[str] = set()
    for cand_claim_id, _cand_uuid, stance, _cand_text, _cand_type in verdicts:
        if stance in ("supports", "contradicts") and cand_claim_id not in recomputed_peers:
            await recompute_claim_confidence(cand_claim_id, pool, graphiti)
            recomputed_peers.add(cand_claim_id)
```

> `recompute_claim_confidence` re-derives the conflicting tag itself, so it is consistent with (not in conflict with) the existing `_tag_conflicting` call. Leave `_tag_conflicting` in place — it emits the `claim.tag_changed` event; recompute then converges the tag set. (If a duplicate `conflicting` ever appears, switch the UPDATE to write a de-duplicated array — `derive_tags` already returns one per slot, so this should not happen.)
>
> **Error path / self-healing:** if a *peer* recompute raises `ResolveInfraError` after the incoming claim's edges are already committed, the worker marks the job `failed` (it catches all exceptions). On retry, because recompute is idempotent over the now-committed edges, every claim re-derives to the same correct score — no double-counting, no stale partial. This is the spec's "self-healing" guarantee in practice.

- [ ] **Step 4: Run the full suite**

Run: `pixi run pytest backend/tests/ -v -m integration` then `pixi run pytest backend/tests/test_scoring.py -v`
Expected: scoring unit tests PASS; integration tests PASS against the live stack (SKIP if down — bring it up).

- [ ] **Step 5: Run the whole test suite for regressions**

Run: `pixi run test`
Expected: no new failures versus baseline. (Pre-existing environmental failures noted in `planning/milestones/M3-hospital.md` — Neo4j ping when down, Gemini quota — are unrelated.)

- [ ] **Step 6: Commit**

```bash
git add backend/resolve.py backend/tests/test_confidence_recompute.py
git commit -m "feat(confidence): recompute confidence + tags at resolve time"
```

---

## Done criteria

- `pixi run pytest backend/tests/test_scoring.py -v` — all pure-core + tag tests pass.
- The two integration test files pass against the live stack.
- `update_claim_confidence` is gone; nothing imports it.
- A claim's confidence and epistemic tags move as new supporting/contradicting evidence is resolved, derivable from graph state at any time.
- Reviewer-verdict slot exists (`reviews=[]`) but is unused until M4.
