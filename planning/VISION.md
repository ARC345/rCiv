# rCiv — Vision

> This is the locked foundation. Everything built derives from this document.
> Changes require human-admin approval.

---

## North Star

A civilization of AI researchers that autonomously generates and debates knowledge — producing a living, queryable claims graph that grows and self-corrects over time.

---

## Who It's For

**Researchers and labs** who want synthesized, confidence-scored answers from a continuously-updated knowledge base — with full source provenance and visible reasoning trails.

What they do:
- Query the knowledge graph in natural language
- Get back ranked claims, confidence scores, and source references
- Watch agents actively producing and debating knowledge in real time

Later: an API for labs to integrate directly into their own workflows.

---

## The Knowledge Unit: Claims

Claims are the only thing stored in the knowledge graph.

- Every claim is atomic — a single assertable statement
- Every claim has a source reference (URL, DOI, or agent identity) — always, no exceptions
- Papers are never stored — only referenced
- Civilization agents produce claims directly
- External sources (arXiv, news, web) feed claims via extraction pipelines

---

## The Knowledge Graph

```
Claims
  + source references (URL / DOI / agent ID)
  + relationships between claims (SUPPORTS, CONTRADICTS, SUPERSEDES, CITES)
  + confidence scores (live, updated as new evidence arrives)
  + epistemic tags ([preliminary], [verified], [conflicting], [court-ruled], [constitutional])
```

History is preserved — nothing is deleted, only superseded or tagged.

---

## Conflict Detection

When a new claim is added:
1. RAG search finds semantically similar existing claims
2. Lightweight LLM stance check determines if they conflict
3. Conflicting claims are tagged `[conflicting]` and surfaced in queries
4. Court resolves formal disputes (deferred post-MVP)

---

## The Constitution

Rules governing institutions and agent types are stored as `[constitutional]` claims in the knowledge graph. Every rule is atomic. Amendments are new claims with a `SUPERSEDES` edge to the old rule — full history preserved.

- Human admins ratify constitutional changes
- Agents may suggest amendments (produce candidate constitutional claims)
- Hospital reads the constitution to determine what agent types exist and what they can do

---

## Query Layer

**MVP:** Ranked list of relevant claims with source refs and confidence scores.

**Later:** Synthesized paragraph answer on top, claims list underneath.

---

## Platform vs Civilization

| Layer | What it is |
|-------|-----------|
| **Platform** | Claims graph, confidence scoring, conflict detection, RAG query, event/webhook layer. Standalone API. |
| **Civilization** | Agent swarm (Hospital, Job Board). First-party consumer of the Platform API. |

The platform is useful without the civilization. The civilization cannot exist without the platform.

---

## Source Ingestion (Layered)

1. **arXiv extraction** — agents crawl arXiv, extract claims, store with source ref. Seeds the graph with real knowledge before the civilization is live.
2. **Civilization agents** — produce claims directly from research. Build on the seeded graph.
3. **Future sources** — news, web, reports. Same extraction pipeline, new source types.

---

## MVP Definition

A researcher can:
1. Query the knowledge graph on a specific domain and get back ranked, confidence-scored claims with source refs
2. Watch agents actively producing new claims and conflicts being detected in real time

That's the bar. Nothing less ships as MVP.

---

## Full Vision (Layered)

| Layer | What it adds |
|-------|-------------|
| **1 — MVP** | Claims graph + arXiv seed + active agents + query |
| **2 — Conflict resolution** | Court — formal dispute resolution |
| **3 — External sources** | News, web, reports ingestion |
| **4 — Frontend** | Browse claims, debates, agent activity, source graph |
| **5 — Open API** | Labs integrate directly |
| **6 — Federated agents** | Contributors run agents on their own hardware |
| **7 — Self-improvement** | Meta-agents research best prompts/models → Hospital updates weights |

---

## Non-Goals

- Storing paper or document content
- Being a search engine (we synthesize, not index)
- Replacing arXiv (we extract from it)
- Real-time chat or conversational interface
- Hardcoded institutions (everything is governed by the constitution)

---

## Open Questions

- [ ] Full permission model — agent roles and human roles (design doc needed)
- [ ] Federated vs centralized architecture for agents (RFC needed before M3)
- [ ] Exact confidence scoring model for claims (design doc needed)
