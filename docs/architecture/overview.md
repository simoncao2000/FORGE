# FORGE Architecture Overview

FORGE v1 is a local-first modular monolith implemented in Python (`services/core/forge_core/`) with a local React + TypeScript UI (`apps/web/`) and a single embedded SQLite database.

## Logical Layers

```text
CLI / Loopback HTTP API / Local Web SPA (apps/web)
  -> Application services (sessions, projects, assessments, exports)
      -> Curriculum graph & content packs (learning/graph.py)
      -> Deterministic learning engine (learning/bkt.py, assistance.py, scheduler.py)
      -> Untrusted AI gateways (tutor, planner, assessor via ModelProvider)
      -> Read-only repository indexer & FTS5 source store
      -> Lab controller -> isolated container runner (Docker, network=false)
      -> SQLite persistence & event ledger (storage/db.py, repositories.py, evidence_store.py)
```

## Core Invariants

1. **Deterministic Learning Engine**: Given the same `learning_events`, `ForgeConfig` (`policy_version()`), and clock, BKT updates, mastery policy evaluation, spaced review scheduling, and daily task ranking produce identical outputs (`services/core/forge_core/learning/`).
2. **Untrusted Model Output**: LLMs propose explanations, skill maps, and rubric drafts, but never directly modify mastery, review dates, permissions, files, or test verdicts. Deterministic execution outcomes outrank model opinion.
3. **Offline-First Operation**: Browsing curriculum content, inspecting past evidence, running local diagnostics/labs, and scheduling reviews function without any configured model provider.
4. **Append-Only Ledger with Reconstructible Views**: `learning_events` records idempotent domain events with monotonic SQLite `sequence` values. `mastery_views` and `reviews` are derived projections rebuilt via `EvidenceStore.replay()`. Scoped deletion (`EvidenceStore.delete_scope()`) is the sole explicit exception and logs a `DataDeleted` event when the learner record remains.
5. **Cross-Platform Paths**: Repository-relative paths use POSIX forward slashes (`PurePosixPath`), and data paths resolve via `get_forge_home()` (`FORGE_HOME`, `%LOCALAPPDATA%\forge` on Windows, `~/.forge` on macOS/Linux).

## Persistence Schema Summary

`services/core/forge_core/storage/migrations/001_initial.sql` defines relational tables for all 15 SPEC §10.1 entities (`learners`, `skills`, `skill_versions`, `projects`, `snapshots`, `project_skills`, `exercise_versions`, `sessions`, `attempts`, `runs`, `grades`, `learning_events`, `mastery_views`, `reviews`, `decisions`, `sources`, `model_calls`) plus `source_chunks` and `source_chunks_fts` (FTS5 `porter unicode61`) kept synchronized by SQLite triggers.
