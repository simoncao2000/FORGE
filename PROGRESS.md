# FORGE v1 Implementation Progress

Last updated: 2026-12-05
Active branch: `main`
Python toolchain: `/Users/sonminhnguyen/Documents/programming/forge/.venv/bin/python` (Python 3.13)
Node toolchain: `v26.14.0`, `pnpm 10.33.0`
Docker daemon: `28.4.0` (`postgres:16` cached locally)

## Completed
- [x] Git repo initialized on `main`
- [x] Virtualenv `.venv` created and `requirements.lock` frozen (`fastapi`, `uvicorn`, `pydantic`, `pyyaml`, `httpx`, `numpy`, `scikit-learn`, `pypdfium2`, `pytest`, `hypothesis`)
- [x] `pyproject.toml`, `.gitignore`, `forge.example.yaml`
- [x] Core error taxonomy (`services/core/forge_core/errors.py`)
- [x] Cross-platform config & policy versioning (`services/core/forge_core/config.py`)
- [x] Domain entities, domain events, and Session/Attempt state machines (`services/core/forge_core/domain/`)

## In Progress (Wave 1)
- [ ] Delegate 1A: SQLite schema (15 entities + FTS5), migrations, `EvidenceStore`, repositories, Phase 0 docs (`threat_model.md`, `overview.md`, ADR-001, `AGENTS.md`, `FORGE_LEARNING.md`)
- [ ] Delegate 1B: Curriculum graph & DAG validator, BKT (`A09`-`A11` + property tests), Mastery policy (`A13`-`A14`), Assistance FSM (`A07`-`A08`), Spaced review & recommendation scheduler (`A15`-`A16`), pure replay reducer (`A12`)
- [ ] Delegate 1C: SourceIndex (FTS5 + SSRF-safe opt-in fetch + prompt-injection data framing), Provider gateway (`Fake`, `OpenAICompatible`, `Anthropic`, budgets, retries), Tutor/Planner/Assessor roles (`A01`-`A03`, `A05`, `A22`)

## Upcoming
- [ ] Wave 2A: Docker isolated runner (`forge-runner-polyglot:v1`, `forge-runner-rust:v1`, `postgres:16` RLS, trusted test controller, quarantine) (`A17`-`A21`, `A23`, `A25`)
- [ ] Wave 2B: Read-only Git indexer (`A04`), project handoff & diff import (`A26`), cited portfolio export (`A27`)
- [ ] Wave 2C: All 8 curriculum packs + `ml_lab.py` (`A23`-`A25`, `A30`)
- [ ] Wave 3A: Unified `ForgeService`, FastAPI loopback/CSRF server, full `forge` CLI + `forge verify`, backup/restore/delete/perf (`A28`, `A29`, `A31`)
- [ ] Wave 3B: React + TypeScript + Vite SPA (`apps/web/`) + keyboard/ARIA accessibility tests (`A32`)

## Key Architectural Decisions & Conventions
1. Modular monolith in `services/core/forge_core/` with SQLite WAL + `PRAGMA foreign_keys=ON` + append-only `learning_events` ledger + transactional derived views.
2. Repo-relative paths stored as POSIX forward slashes (`PurePosixPath`) for macOS/Windows parity.
3. Protected test suites never mounted inside learner writable container workspaces; host `TrustedTestController` grades structured outputs independently of untrusted `stdout`.
4. No V2 features (`Section 7.4` trained logistic KT, IDE extension, external agent live orchestration, Jira/Notion, vector DB, FSRS) in v1.
