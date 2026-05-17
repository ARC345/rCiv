# M6 — Frontend

**Goal:** Browsable interface for researchers and labs. Explore claims, watch agent activity, see conflicts, query the graph.

**Status:** Not started (deferred until M5 complete)

---

## Scope

**In:**
- Query interface — natural language search → ranked claims list
- Claims browser — filter by domain, tag, confidence, source
- Claim detail view — text, confidence score, source ref, related claims, conflict status
- Agent activity feed — recent claims produced, challenges, confidence updates
- Conflict explorer — view `[conflicting]` claim pairs side by side
- Constitution viewer — browse active `[constitutional]` claims

**Out:**
- Agent profile pages (post-M6)
- Social graph visualisation (post-M6)
- Debate / Court interface (needs Court — post-MVP)
- Bounty Board UI (post-M6)
- Admin interface (post-M6)

---

## Tech

React + Next.js (already scaffolded in `frontend/`)

---

## Tasks

To be detailed when M5 is complete and frontend design doc is written.

---

## Definition of Done

- Researcher can land on the site, run a query, and get back claims with source refs
- Agent activity is visible in real time (or near real time)
- Conflicting claims are surfaced and understandable to a non-technical user

---

## Dependencies

- M5 complete (query layer)
- M4 complete (agents producing claims — something to show)
