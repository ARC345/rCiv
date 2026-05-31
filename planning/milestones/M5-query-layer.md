# M5 — Query Layer

**Goal:** Researchers can query the knowledge graph in natural language and get back ranked, confidence-scored claims with source references.

**Status:** Not started

---

## Scope

**In:**
- `POST /query` — natural language input → ranked claims list
- Each result: `{claim_text, confidence, tags, source_url, source_type, agent_id}`
- Results ranked by: confidence score + semantic relevance
- Filterable by: domain, tag, confidence range, source type
- Hybrid search via Graphiti: semantic + BM25 + graph traversal
- Conflicting claims surfaced together (not hidden)
- Response includes conflict indicators when present

**Out:**
- Synthesized paragraph answer (Layer 2 — post-MVP)
- Conversational / chat interface
- Saved queries or query history
- Frontend (M6)

---

## Tasks

- [ ] **T1** — Write failing tests for query endpoint with seeded claims
- [ ] **T2** — Implement `POST /query` — accepts `{query, filters}`, runs Graphiti hybrid search, returns ranked claims
- [ ] **T3** — Implement result ranking — combine semantic score + confidence score into final rank
- [ ] **T4** — Implement conflict surfacing — when results include `[conflicting]` pairs, group and flag them in response
- [ ] **T5** — Implement query filters — domain, tag, confidence range, source type
- [ ] **T6** — Load test with seeded cs.AI claims — query latency acceptable under realistic load
- [ ] **T7** — Integration tests: query returns correct claims, conflicts surfaced, filters work

---

## Definition of Done

- Natural language query returns ranked claims with confidence scores and source refs
- Conflicting claims are surfaced together and flagged — not hidden from results
- Filters work correctly
- Query latency acceptable on seeded dataset
- Tests passing

---

## Dependencies

- M1 complete (claims in graph, Graphiti search)
- M2 complete (real claims in graph to query against)
