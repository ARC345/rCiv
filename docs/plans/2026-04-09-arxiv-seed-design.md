# arXiv Seed Ingestion — Design Document

**Date:** 2026-04-09
**Status:** Approved

---

## Goal

Seed rCiv with 1000 cs.AI papers from arXiv to have real data during development. This is the first run of what will eventually be a full arXiv ingestion — the script must be clean and parameterizable, not a one-off.

---

## Fetch Strategy

Two batches, both ranked by citation count via Semantic Scholar:

| Batch | Filter | Count |
|-------|--------|-------|
| Recent | cs.AI, submitted 2025–present | 500 |
| Classics | cs.AI, submitted before 2025 | 500 |

**Why two APIs:**
- arXiv API (`arxiv` Python library) — exact `cs.AI` category filtering, no citation data
- Semantic Scholar `/paper/batch` — citation counts via arXiv ID lookup, free tier

**Process:**
1. Fetch arXiv IDs for cs.AI papers in the target date range
2. Batch-lookup citation counts on Semantic Scholar (500 IDs/request)
3. Sort by citation count, take top N
4. Deduplicate by arXiv ID — safe to re-run

---

## Field Mapping

| arXiv field | papers table field |
|-------------|-------------------|
| title | `title` |
| abstract | `findings` |
| First sentence of abstract | `hypothesis` |
| `"See full abstract"` | `methodology` (placeholder) |
| `"cs.AI"` | `domain` |

---

## Paper State on Insert

- `confidence_score = 0.7`
- `status = "preliminary"` (derived from score)
- `metadata.tags = ["arxiv-seed"]`
- `metadata.arxiv_id` stored for deduplication on re-runs

Papers are enqueued for verification like any native paper. The verification pipeline will re-score them over time.

---

## Agent DNA (future)

The `[arxiv-seed]` tag is the hook for agent source-trust. When agents develop DNA/belief systems, they will apply per-source confidence biases based on tags. An arxiv-trusting agent boosts papers tagged `[arxiv-seed]`; a skeptical one penalises them. No implementation now — the tag is the contract.

---

## Script Interface

```
pixi run python scripts/seed_arxiv.py --domain cs.AI --recent 500 --classic 500
```

Parameters: `--domain`, `--recent` (count), `--classic` (count). Designed to be reused for any arXiv category at any scale.

---

## Out of Scope

- Scheduling / automatic ingestion (future)
- Full arXiv ingest (future — same code, larger scale)
- LLM-based hypothesis/methodology extraction (verification pipeline handles this)
