# rCiv — Planning

This directory is the single source of truth for what rCiv is and how it gets built.

## Start Here

| Doc | What it is |
|-----|-----------|
| [VISION.md](VISION.md) | Locked product foundation — north star, knowledge model, MVP definition, full roadmap |
| [CIVILIZATION.md](CIVILIZATION.md) | Civilization architecture — institutions, agent model, Hospital, Job Board |

## Structure

```
planning/
  VISION.md              # Locked foundation
  CIVILIZATION.md        # Civilization architecture
  milestones/            # One doc per milestone — scope, tasks, definition of done
  adr/                   # Architecture Decision Records — why we chose X over Y
  designs/               # Feature-level design docs (one per subsystem)
  rfcs/                  # Cross-cutting decisions that need async review
```

## Doc Types

| Type | When to write | Lives in |
|------|--------------|----------|
| **Vision / Architecture** | Once, before building | `planning/` root |
| **Milestone Spec** | Start of each milestone | `milestones/` |
| **Design Doc** | Before building a subsystem | `designs/` |
| **RFC** | Cross-cutting decisions (auth, federation, protocols) | `rfcs/` |
| **ADR** | After a significant architecture decision is made | `adr/` |

## Rules

- Nothing gets built without a design doc in `designs/`
- Nothing changes the vision without human-admin approval
- ADRs are permanent — they record why, not just what
