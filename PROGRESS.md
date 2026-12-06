# FORGE v1 Implementation Progress

Last updated: 2026-12-05
Active branch: `main`
Python toolchain: `/Users/sonminhnguyen/Documents/programming/forge/.venv/bin/python` (Python 3.13)
Node toolchain: `v26.14.0`, `pnpm 10.33.0`
Docker daemon: `28.4.0` (`postgres:16` cached locally)

## Completed
- [x] Phase 0 Foundation: Git repo, `.venv` + `requirements.lock`, `pyproject.toml`, `forge.example.yaml`, `errors.py`, `config.py`, `domain/` (all 15 entities, 14 domain events, Session & Attempt FSMs), SQLite schema (`001_initial.sql` + FTS5 triggers), `EvidenceStore` (idempotent append, replay, backup/restore, scoped deletion), `ForgeRepository`, Phase 0 docs (`threat_model.md`, `overview.md`, ADR-001, `AGENTS.md`, `FORGE_LEARNING.md`)
- [x] Phase 1 Learning Engine: `graph.py` (DAG & version migration validator), `bkt.py` (`A09`-`A11` + Hypothesis tests), `assistance.py` (`A07`-`A08`), `mastery.py` (`A12`-`A14` replay reducer & policy gate), `scheduler.py` (`A15`-`A16` DST/timezone & 1,000-skill planner), `evaluation.py` (Section 14 descriptive metrics)
- [x] Phase 2 Tutor & Retrieval: `SourceIndex` (FTS5 + SSRF-safe opt-in fetch + `<untrusted_data>` framing), `ProviderGateway` (`FakeModelProvider`, `OpenAICompatibleProvider`, `AnthropicProvider`, consent/budget/retries/timeout/cancel), `Tutor`/`CurriculumPlanner`/`Assessor` (citation validation, tests-outrank-LLM rule, leakage guard) (`A01`-`A03`, `A05`, `A22`)
- Verified: `pytest` -> `72 passed, 1 skipped` (`test_a02_live_provider_smoke` blocked/skipped without live credentials)

## In Progress (Wave 2 — Native Antigravity Subagents)
- [ ] Wave 2A: Docker isolated runner (`forge-runner-polyglot:v1`, `forge-runner-rust:v1`, `postgres:16` RLS, trusted black-box controller, lab quarantine) (`A17`-`A21`, `A23`, `A25`)
- [ ] Wave 2B: Read-only Git project indexer (`A04`), project handoff & diff import (`A26`), cited portfolio export (`A27`)
- [ ] Wave 2C: All 8 curriculum packs + `ml_lab.py` (`A23`-`A25`, `A30`)

## Upcoming (Wave 3)
- [ ] Wave 3A: Unified `ForgeService`, FastAPI loopback/CSRF server, `forge` CLI + `forge verify`, backup/restore/delete/perf (`A28`, `A29`, `A31`)
- [ ] Wave 3B: React + TypeScript + Vite SPA (`apps/web/`) + keyboard/ARIA accessibility tests (`A32`)

## Key Architectural Decisions & Conventions
1. Modular monolith in `services/core/forge_core/` with SQLite WAL + `PRAGMA foreign_keys=ON` + append-only `learning_events` ledger + transactional derived views.
2. Repo-relative paths stored as POSIX forward slashes (`PurePosixPath`) for macOS/Windows parity.
3. Protected test suites never mounted inside learner writable container workspaces; host `TrustedTestController` grades structured outputs independently of untrusted `stdout`.
4. No V2 features (`Section 7.4` trained logistic KT, IDE extension, external agent live orchestration, Jira/Notion, vector DB, FSRS) in v1.
