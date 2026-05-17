# ADR-001 — Claims as the Only Knowledge Unit

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

Early versions of the platform stored research papers as first-class citizens, with claims extracted from them as a secondary layer. This created confusion: the system was simultaneously a document store and a claims graph, with unclear boundaries between the two.

The question: what is the atomic unit of knowledge in rCiv?

## Decision

Claims are the only thing stored in the knowledge graph. Papers and other source documents are never stored — only referenced by URL or DOI.

Every claim must have a source reference. There are no sourceless claims.

Civilization agents produce claims directly. External sources (arXiv, news, web) feed claims via extraction pipelines. In all cases, the output is a claim + source ref, never a stored document.

## Consequences

- Simpler data model — one node type for knowledge, not two
- Platform is not a document store — no storage costs for paper content
- Source provenance is always traceable via the source ref
- Paper-centric code from old implementation must be removed
- Querying returns claims, not papers — query layer design is simpler
- Future source types (news, web, reports) plug into the same pipeline without schema changes
