# FORGE v1 Implementation Progress

Last updated: 2026-12-05
Active branch: `main`
Python toolchain: `.venv/bin/python` (Python 3.13.13)
Node toolchain: `v26.14.0`, `pnpm 10.33.0`
Docker daemon: `28.4.0`

Pinned Runner Images Built/Verified:
- `forge-runner-polyglot:v1` (`forge-runner-polyglot@sha256:5bcd1ebbcd9a9b59cdc630b64fc3fd1fda2d254348f100d0f28894e45725598d`)
- `forge-runner-rust:v1` (`forge-runner-rust@sha256:42d0559e78ccc5132695fdc7214638fa44fcef2767912cf90cb2387107f0d196`)
- `postgres:16` (`postgres@sha256:ca0bd484cb98bf4b24eb1010e73fb3fcbd6714d240fbc1a10eea5b7dbecb641d`)

## Completed (Phases 0–6 — v1 Complete)
- [x] Phase 0 Foundation (`1432148`, `0ae1e19`): config, domain entities/events/FSMs, SQLite WAL+FTS5 schema (`001_initial.sql`), `EvidenceStore`, `ForgeRepository`, threat model, architecture overview, ADR-001, `AGENTS.md`, `FORGE_LEARNING.md`
- [x] Phase 1 Learning Engine (`0ae1e19`): DAG validator (`A06`), BKT (`A09`-`A11` + Hypothesis property suite), Assistance FSM (`A07`-`A08`), Mastery policy & deterministic replay (`A12`-`A14`), DST-safe spaced review & recommendation scheduler (`A15`-`A16`), Section 14 evaluation metrics
- [x] Phase 2 Tutor & Retrieval (`0ae1e19`): `SourceIndex` (FTS5 + SSRF-safe opt-in fetch + `<untrusted_data>` framing), `ProviderGateway` (`Fake`, `OpenAICompatible`, `Anthropic`), `Tutor`/`CurriculumPlanner`/`Assessor` (`A01`-`A03`, `A05`, `A22`)
- [x] Phase 3 Isolated Runner (`55a4378`): Dockerfiles + `setup_runners.py`, `isolation.py`, `TrustedTestController`, `PostgresRLSRunner`, `quarantine.py`, ADR-002 (`A17`-`A21`, `A23`, `A25`)
- [x] Phase 4 Project-Aware Learning & Portfolio Export (`55a4378`): read-only Git indexer (`A04`), handoff & diff import (`A26`), cited secret-redacted portfolio exporter (`A27`)
- [x] Phase 5 Curriculum & ML Lab (`55a4378`): 8 curriculum packs (`50` skills, `18` quarantined runnable/simulated/Postgres/Rust/PDFium labs), `sample.pdf`, `ml_synthetic_events.csv`, `ml_lab.py` (`A23`-`A25`, `A30`)
- [x] Phase 6 Application, UI, CLI & Release Gates: `ForgeService`, loopback/CSRF FastAPI server + static SPA serving, full `forge` CLI + `forge verify`, React 19 + TS + Vite SPA (`apps/web/`) with dark/light themes, EN/VI conceptual toggle, offline UX, `A32` accessibility suite, `README.md`, `traceability_matrix.md`, `performance_report.md` (`A28`-`A32`)

## Agent-First Refactor (v1.1.0, uncommitted on `main`)
- [x] Service: `agent_client` validation + attribution, session handoff bundle (`get_session`), `record_session_context`, closed-session guards, `propose_assessment`, `propose_transfer_exercise`, provider-free qualitative `pending` grades, shared `_record_regrade`
- [x] Storage: `002_agent_first.sql` (`sessions.agent_client`, `sessions.context_summary`, `grades.evidence_source` with backfill)
- [x] Adapters: `forge_core/mcp/` (24 tools, stdio `MCPServer`), `forge mcp`, `forge tool`
- [x] Skill `skills/forge/SKILL.md`, setup `docs/agents/SETUP.md`, ADR-003, SPEC §2.0
- [x] Web companion dashboard: evidence-source badges, last agent + handoff note, tutor only with a provider
- [x] Tests: `tests/unit/test_agent_first.py`, `tests/integration/test_mcp_stdio.py` (real stdio, restart handoff, integrity, Docker run)
- Agent verification: Claude Code and OpenCode connected locally; Codex config accepted (no live model call); Antigravity documented only

## Blocked / Environment Notes
- `A02` live remote provider smoke test (`test_a02_live_provider_smoke`) is `BLOCKED` unless `FORGE_LIVE_PROVIDER_TEST=1` and remote API credentials + explicit consent are configured. In-process HTTP transport (`OpenAICompatibleProvider` & `AnthropicProvider`) passes locally.
- Windows runtime execution was not tested on a native Windows host (path handling uses `pathlib.Path` + `PurePosixPath` cross-platform helpers).
