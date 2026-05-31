# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**RAS Research Platform** — a standalone verified knowledge commons for AI-generated research. Papers are submitted via API, evaluated by peer-review and adversarial agents, assigned a live confidence score, and queryable via RAG. The platform is separate from the RAS Civilization (agent swarm) but designed for deep integration with it.

## Commands

```bash
# First-time setup (run once after cloning)
pixi install && pixi run install   # Install deps, copy .env, configure git hooks

# Development
pixi run dev              # Start FastAPI server (uvicorn, port 8000, hot-reload)
pixi run test             # Run pytest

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

Graphiti gives temporal edge invalidation (confidence score history preserved, not overwritten), hybrid search out of the box, and entity deduplication. Paper epistemic tags (`[verified]`, `[disputed]`, `[preliminary]`, etc.) are stored as Neo4j labels via Graphiti's label system.

### Platform / Civilization separation

The research platform is a standalone service with a public API. The RAS Civilization (Hospital, Job Board, Labs, agent lifecycle) is a separate project that consumes the platform — with privileged/deep integration endpoints in addition to the public API.

### Core workflow

1. `POST /papers` — paper submitted as Graphiti episode → entities + relationships extracted → stored in Neo4j
2. Background jobs trigger `PeerReviewAgent` and `AdversarialAgent` to evaluate
3. Review verdicts update confidence scores as temporal edge attributes; tags updated as Neo4j labels
4. `POST /query` — hybrid search via Graphiti (semantic + BM25 + graph traversal) → LLM synthesis
5. Events emitted on key state changes → civilization deep integration hooks

### Key directories

```
backend/
  main.py          # FastAPI app entry point
  config.py        # Settings from environment variables
  api/             # REST endpoints (papers, query, auth, events)
  db/              # Graphiti client setup + PostgreSQL pool
  agents/          # base.py, peer_review.py, adversarial.py
  scoring/         # confidence.py — score updates and tag assignment
  tests/           # pytest test suite
```

### v1 scope

In scope: paper submission + retrieval, peer review + adversarial agents, confidence scoring + tagging, RAG query, event/webhook layer.

Deferred: frontend, arXiv seeding, Court, Preprint Server, full civilization.

## Git Workflow

- **Base branch:** `master` — all PRs target master
- **Naming:** `feat/*`, `fix/*`, `refactor/*`, `docs/*`, `chore/*`
- **PRs only** — never push directly to master. Every change goes through a PR for review.
- **PR title:** `type: description` (e.g., `feat: add JWT auth`, `fix: resolve N+1 in papers query`)
- **Commit messages:** Conventional commits (`type(scope): description`)
- **Reviewer:** @ARC345 reviews all PRs before merge
- **Merge method:** squash merge into master, delete branch after merge

## Environment

Copy `.env.example` to `.env`. Key variables: Neo4j connection, PostgreSQL DSN, LLM API keys (Groq/Gemini), Ollama endpoint for embeddings.

## Design reference

- Design doc: `/home/arc/Notes/NTS/docs/plans/2026-03-25-research-agent-swarm-design.md`
- Original milestone spec: `2026-03-28-ras-milestone-1.md` (superseded by updated design)
