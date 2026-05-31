# ADR-002 — Graphiti + Neo4j as the Graph Layer

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

The knowledge graph needs: temporal edges (confidence score history preserved, not overwritten), hybrid search (semantic + BM25 + graph traversal), entity deduplication, and node labels for epistemic tags.

Options considered:
- Raw Neo4j + Qdrant (vector search separate)
- KuzuDB (embedded graph DB)
- Graphiti on top of Neo4j

## Decision

Use Graphiti (Apache 2.0) on top of Neo4j.

Graphiti is a temporal knowledge graph engine purpose-built for AI agent memory. It handles temporal edge invalidation (confidence history preserved as superseded edges, not deleted), hybrid search out of the box, entity deduplication, and Neo4j label management. Replaces the need for a separate vector store (Qdrant).

## Consequences

- Temporal edge invalidation means confidence score history is fully preserved — audit trail built in
- Hybrid search (semantic + BM25 + graph traversal) available without additional infrastructure
- Epistemic tags (`[verified]`, `[conflicting]`, etc.) map directly to Neo4j labels via Graphiti
- KuzuDB and Qdrant removed from stack
- Neo4j is a required dependency (via docker-compose)
- Graphiti API is the primary interface to the graph — raw Neo4j queries avoided where possible
