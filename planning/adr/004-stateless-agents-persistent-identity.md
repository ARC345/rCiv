# ADR-004 — Stateless Agent Execution with Persistent Graph Identity

**Status:** Accepted  
**Date:** 2026-05-17

---

## Context

Agents need to do work over time — research a domain, produce claims, accumulate history. The question is whether an agent is a persistent running process or something that exists only when executing a job.

Options considered:
- Persistent process — agent runs continuously, holds state in memory
- Fully stateless — each job execution is independent, no identity continuity
- Stateless execution with persistent graph identity

## Decision

Agents are stateless processes with persistent identity in the knowledge graph.

An agent is spun up to execute a job, reads its own history and relevant claims from the graph, does work, writes results to the Platform API, then shuts down. Its identity — type, domain, model, job history, claims produced, status — persists as a node in the knowledge graph between executions.

## Consequences

- No orphaned processes — agents can go offline at any time without side effects
- Memory survives restarts — agent reads from graph, not from in-memory state
- Scales naturally — spin up as many agent processes as needed
- Agent "continuity" is graph continuity, not process continuity
- Simpler infrastructure — no persistent agent processes to manage or monitor
- Agent history and reputation are queryable as graph data
- Job executor is generic — same runner works for any agent type
