# FORGE v1 Implementation Progress

Last updated: 2026-12-05
Active branch: `main`
Python toolchain: `/Users/sonminhnguyen/Documents/programming/forge/.venv/bin/python` (Python 3.13)
Node toolchain: `v26.14.0`, `pnpm 10.33.0`
Docker daemon: `28.4.0` (`forge-runner-polyglot:v1`, `forge-runner-rust:v1`, `postgres:16` verified)

## Completed
- [x] Phase 0 Foundation: Git repo, `.venv` + `requirements.lock`, `pyproject.toml`, `forge.example.yaml`, `errors.py`, `config.py`, `domain/`, SQLite `001_initial.sql` + FTS5, `EvidenceStore`, `ForgeRepository`, threat model & ADR-001
- [x] Phase 1 Learning Engine: `graph.py` (`A06`), `bkt.py` (`A09`-`A11` + Hypothesis tests), `assistance.py` (`A07`-`A08`), `mastery.py` (`A12`-`A14`), `scheduler.py` (`A15`-`A16`), `evaluation.py`
- [x] Phase 2 Tutor & Retrieval: `SourceIndex` (FTS5 + SSRF-safe fetch + `<untrusted_data>` framing), `ProviderGateway`, `Tutor`/`CurriculumPlanner`/`Assessor` (`A01`-`A03`, `A05`, `A22`)
- [x] Phase 3 Isolated Runner: `docker/Dockerfile.{polyglot,rust}`, `scripts/setup_runners.py`, `isolation.py`, `controller.py`, `postgres_runner.py`, `quarantine.py` (`A17`-`A21`)
- [x] Phase 4 Project-Aware Learning & Portfolio Export: read-only `indexer.py` (`A04`), `workflow.py` (`A26`), `export/portfolio.py` (`A27`)
- [x] Phase 5 Curriculum Expansion & ML Lab: all 8 packs (`50` skills, all `18` executable/simulated/Postgres/Rust/PDFium labs quarantined & verified), `sample.pdf`, `ml_synthetic_events.csv`, `ml_lab.py` (`A23`-`A25`, `A30`)
- Verified: `pytest` -> `90 passed, 1 skipped` (`test_a02_live_provider_smoke` blocked/skipped without live external API key)

## In Progress (Wave 3 — Native Antigravity Subagents)
- [ ] Wave 3A: Unified `ForgeService` (`services.py`), FastAPI loopback/CSRF server (`api/`), full `forge` CLI + `forge verify` (`cli/`), `scripts/measure_perf.py`, `A28`/`A29`/`A31` conformance & integration tests
- [ ] Wave 3B: React + TypeScript + Vite SPA (`apps/web/`) with all 5 surfaces, EN/VI conceptual toggle, dark/light themes, offline UX, keyboard/ARIA accessibility tests (`A32`)

## Upcoming (Gate 3)
- [ ] Install editable package, build & test `apps/web/`, run `scripts/measure_perf.py`, `forge doctor`, `forge verify`, complete `README.md` + `docs/evaluation/traceability_matrix.md` + `docs/evaluation/performance_report.md`, and final commit.
