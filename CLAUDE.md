# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**RAS Research Platform** — a standalone verified knowledge commons for AI-generated research. **Claims** are the only stored knowledge unit: each is submitted via API with a source reference, resolved into a canonical knowledge graph (one node per distinct meaning; source-aware dedup via LLM equivalence verdict), assigned a confidence score and epistemic tags, and queryable via RAG. The platform is separate from the RAS Civilization (agent swarm) but designed for deep integration with it.

See `docs/superpowers/specs/2026-05-30-canonical-claims-dedup-design.md` for the canonical-claims design and `planning/milestones/M1-claims-platform.md` for milestone status.

## Commands

```bash
# First-time setup (run once after cloning)
pixi install && pixi run install   # Install deps, copy .env, configure git hooks

# Development
pixi run dev              # Start FastAPI server (uvicorn, port 8000, hot-reload)
pixi run test             # Run pytest
pixi run create-key --role owner --name me    # Make an API key (all endpoints need one)
pixi run seed -- --domain cs.AI --count 500   # M2 arXiv claim seeding (needs dev server up)

# Infrastructure
docker compose up -d      # Start Neo4j + PostgreSQL
docker compose down       # Stop services

# Frontend (deferred — not in v1)
cd frontend && npm install && npm run dev
```

## Architecture

### Stack

- **Graphiti** (Apache 2.0) — temporal knowledge graph engine on top of Neo4j. Replaces raw Neo4j schema management and Qdrant. Handles temporal edges, hybrid search (semantic + BM25 + graph traversal), entity deduplication, and node labels.
- **Neo4j** — graph backend for Graphiti
- **PostgreSQL** — operational state (async job queue, API keys)
- **LiteLLM** — multi-provider LLM abstraction (Groq, Gemini, Cerebras)
- **FastAPI** — async REST API

### Why Graphiti instead of raw Neo4j + Qdrant

Graphiti gives temporal edge invalidation (confidence score history preserved, not overwritten), hybrid search out of the box, and node retrieval for identity resolution. Claim epistemic tags (`[preliminary]`, `[verified]`, `[conflicting]`, `[constitutional]`, etc.) are stored on the claim row in PostgreSQL; claim nodes carry their labels in Graphiti.

### Platform / Civilization separation

The research platform is a standalone service with a public API. The RAS Civilization (Hospital, Job Board, Labs, agent lifecycle) is a separate project that consumes the platform — with privileged/deep integration endpoints in addition to the public API.

### Core workflow

1. `POST /claims` — claim + source stored in PostgreSQL as a `pending` row (claim, `claim_sources` link), and a `resolve` job enqueued. The graph node is created only *after* identity resolution.
2. Background worker (advisory lock + lease with heartbeat) runs `resolve.run_resolve`: hybrid node search (threshold-gated) → `ClaimStanceAgent` 4-way verdict (`equivalent`/`supports`/`contradicts`/`unrelated`) per candidate, with source context. Infra failures (graph/embedder down) raise `ResolveInfraError` → job runs again with a delay, then `failed` after 6 attempts (never silently completed). An LLM outage does the same. Jobs run one at a time by design: parallel resolution would miss merges.
3. `equivalent` (first resolution, non-amendment) → guarded **merge**: claim_type must match AND `MergeConfirmAgent` (stronger model, `MERGE_CONFIRM_MODEL`) must confirm interchangeability — otherwise downgraded to a `SUPPORTS` edge. Confirmed → merge into the canonical claim: re-point the source, log `claim_merges` (auditable/reversible), tombstone `status='merged'`. Otherwise → create the canonical node, write `SUPPORTS`/`CONTRADICTS`/`SUPERSEDES` edges (stable IDs, so a retry adds no duplicates), tag `[conflicting]` on contradictions, recompute confidence, then set `status='resolved'`.
4. `POST /query` — hybrid node search via Graphiti → rank (confidence × relevance × recency) → LLM synthesis. Merged tombstones never surface.
5. Events (`claim.created`, `claim.resolved`, `claim.merged`, `claim.conflict_detected`, …) emitted on state changes → civilization deep integration hooks.

Confidence is a Beta-model score from sources and stance edges (`scoring/confidence.py`). All endpoints need an API key with a role (`auth.py`), except health, readiness, the dashboard page and the API docs. A new route must use `require_role`; `test_auth.py` fails if it does not.

Production deployment: `docs/deployment.md`, `deploy/compose.yml`, and `deploy/smoke-test.sh`.

### Key directories

```
backend/
  main.py          # FastAPI app entry point
  config.py        # Settings from environment variables
  constants.py     # Thresholds + limits
  api/             # REST endpoints (claims, sources, query, webhooks)
  db/              # init.py (schema), claims_graph.py (node/edge ops), graphiti_client, postgres pool
  agents/          # base.py, claim_stance.py (4-way stance verdict)
  resolve.py       # identity resolution + edge inference for one claim
  worker.py        # background job poller/dispatcher
  scoring/         # confidence.py (Beta model), ranking.py (query ranking)
  tests/           # pytest test suite
ingest/            # M2 producer-side seed tool (no backend imports; HTTP-only seam)
  arxiv.py         # discovery (Atom API); body.py (ar5iv), chunk.py, extract.py (LLM)
  client.py        # PlatformClient; seed.py = orchestrator/CLI
```

### v1 (M1) scope

In scope: claim submission + canonical resolution (source-aware dedup), conflict detection + tagging, challenge endpoint, RAG query, event/webhook layer.

Deferred: frontend, the full arXiv seed run, Court, full civilization.

## Environment

Copy `.env.example` to `.env`. Key variables: Neo4j connection, PostgreSQL DSN, LLM API keys (Groq/Gemini), Ollama endpoint for embeddings.

## Design reference

- Design doc: `/home/arc/Notes/NTS/docs/plans/2026-03-25-research-agent-swarm-design.md`
- Original milestone spec: `2026-03-28-ras-milestone-1.md` (superseded by updated design)
