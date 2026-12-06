# ADR-001: Modular Monolith and Append-Only Event Ledger on SQLite

- **Status**: Accepted
- **Date**: 2026-12-05
- **Phase**: 0 (Foundation)

## Context

FORGE targets a single engineer running locally on a 16 GB laptop without GPU requirements, hosted databases, or cloud accounts (`SPEC.md` §1.1, §4). At the same time, mastery progression, regrading, policy version changes, backup/restore (`A28`), and scoped deletion (`A29`) require strict auditability, crash resilience, and deterministic state reconstruction (`A12`).

## Decision

1. **Deploy as a Modular Monolith (`services/core/forge_core/`)**: Organize domain models, learning intelligence, retrieval, agent tool surface (`mcp`), project indexing, runner control, export, and storage as internal Python modules behind explicit interfaces (`SPEC.md` §4.1), avoiding external services such as Redis, Kafka, Postgres daemons, or standalone vector databases.
2. **Use SQLite in WAL Mode (`storage/db.py`)**: Enable `PRAGMA foreign_keys = ON`, `journal_mode = WAL`, `synchronous = NORMAL`, `busy_timeout = 5000`, `secure_delete = ON`, and built-in FTS5 (`source_chunks_fts`) for local lexical retrieval.
3. **Adopt an Append-Only Event Ledger (`learning_events`) + Transactional Replay (`EvidenceStore`)**:
   - Record every state-changing domain fact via `EvidenceStore.append()` with a unique `idempotency_key` and SQLite `AUTOINCREMENT` `sequence`.
   - Maintain `mastery_views` and `reviews` as derived projections updated atomically inside `EvidenceStore.replay(reducer_fn)`.
   - Enforce submitted-attempt immutability in `ForgeRepository` (`submission_locked` guard raising `StateTransitionError`).
   - Support scoped privacy deletion (`EvidenceStore.delete_scope()`) that removes targeted events/artifacts inside a single transaction, records `DataDeleted` when the learner remains, and replays remaining events.

## Consequences

- **Positive**: Zero operational setup; deterministic state recovery across crashes, regrades, and policy updates; atomic file-level backup/restore (`sqlite3.Connection.backup()` + `os.replace()`); low memory footprint well within the 1 GB idle target (`A31`).
- **Negative / Trade-offs**: Single-writer SQLite transactions (`BEGIN IMMEDIATE`) serialize concurrent writes; large multi-user concurrency is out of scope for v1. Schema migrations must preserve backward compatibility or re-derive views cleanly from `learning_events`.
