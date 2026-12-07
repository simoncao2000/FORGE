# FORGE v1 Implementation Progress

Last updated: 2026-12-07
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

## Agent-First & In-App LLM Removal (v1.1.0+)
- [x] Service: `agent_client` validation + attribution, session handoff bundle (`get_session`), `record_session_context`, closed-session guards, `propose_assessment`, `propose_transfer_exercise`, qualitative `pending` grades, shared `_record_regrade`
- [x] Storage: `002_agent_first.sql` (`sessions.agent_client`, `sessions.context_summary`, `grades.evidence_source` with backfill) and `003_drop_model_calls.sql` (drops legacy `model_calls` table)
- [x] Adapters: `forge_core/mcp/` (24 tools, stdio `MCPServer`), `forge mcp`, `forge tool`
- [x] Removed in-app LLM integration completely: deleted `services/core/forge_core/tutoring/`, removed `/api/v1/tutor/ask`, removed in-app tutor UI and credential/adapter config (legacy `providers:` config sections ignored with deprecation warning)
- [x] Skill `skills/forge/SKILL.md`, setup `docs/agents/SETUP.md`, ADR-003 (amended), SPEC updated
- [x] Web companion dashboard: evidence-source badges, last agent + handoff note, no in-app tutor
- [x] Tests: `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py`, `tests/unit/test_agent_first.py`, `tests/integration/test_mcp_stdio.py`
- Agent verification: Claude Code and OpenCode connected locally; Codex config accepted (no live model call); Antigravity documented only

## Agent-Authored Curriculum & Empty-by-Default Installs (v1.2.0-dev)
- [x] Storage: `004_agent_authored_curriculum.sql` adds `origin`/`author`/`difficulty` on `skills`, normalized `skill_prerequisites` edge table (with backfill), inline execution & provenance columns on `exercise_versions`, `learning_objectives` on `learners`/`sessions`, and `runs.test_author`
- [x] Removed `content/packs/`, `load_curriculum`, `check_content_migration`, and `_sync_curriculum`; DB is the sole source of truth and fresh `forge init` starts empty (`0` skills, `0` exercises)
- [x] Authoring tools (MCP + `forge tool`, now 31 tools total): `forge_upsert_skill`, `forge_add_prerequisite`, `forge_remove_prerequisite`, `forge_create_exercise` (quarantined + hash-frozen + superseding versions), `forge_set_learning_objectives`, plus `forge_list_activity` and `forge_list_sessions`
- [x] Dashboard read endpoints: `GET /api/v1/activity`, `GET /api/v1/sessions`, `GET /api/v1/agent/status`; honest unassessed reporting (`p: null`, `fraction: null` on zero denominators)
- [x] Safe migration: `forge content purge-preloaded` (`--dry-run` default, `--yes` writes backup via `backup_data`, keeps items with history as `legacy_pack`, idempotent)
- [x] Security & review hardening: excluded `hints` from `_public_exercise_dict`, enforced closed-session guards on draft/hint/submit, restricted `propose_assessment` to qualitative exercises, bounded tool inputs, tagged `SOLUTION_REVEALED` with `agent_client`, fixed `forge tool` string arg parsing
- [x] Quarantine & Postgres RLS hardening (rounds 4–9, `c87be7e`..`ca5a209`): starter-overlay and no-op quarantine invariants, `python3 -I` harness isolation, strict canonical path validation, least-privilege `forge_learner` Postgres execution, direct non-superuser check roles, frozen baseline object/ACL/data state, SQLSTATE `42501` denial grading, and 0-row denied `UPDATE`/`DELETE` checks; round-9 security review passed with 0 high findings (residual low limitations recorded in ADR-004)
- [x] Docs: ADR-004, updated `skills/forge/SKILL.md`, `SPEC.md`, `README.md`, `docs/agents/SETUP.md`, `CHANGELOG.md`

## Dashboard Rebuild (v1.2.0-dev)
- `apps/web` rebuilt on Astryx; 8 views, light/dark, empty states per view, no demo data. Verified against a real API seeded through `forge tool` (incl. a Docker-run `verified_execution` attempt and scheduled review). Screens at 320/768/1024/1440, both themes, plus fresh-home empty states.
- Fixed narrow-viewport (320px) Evidence Limitations text overflow (`cbbbb97`).
- Not built: command palette (`⌘K`), project import/approval/handoff UI (agent-driven now).

## Packaging, One-Line Installers & Release (v1.2.0)
- [x] Self-contained wheel packaging (`pyproject.toml`, `scripts/build_release.py`, `config.py` fallbacks): bundles SQL migrations, pre-built `apps/web/dist/`, `skills/forge/SKILL.md`, runner Dockerfiles, and `content/fixtures/` inside `forge_core`
- [x] Zero-clone CLI setup commands: `forge --version`, `forge skill --install <agent>`, `forge runners build --with-postgres`
- [x] Cross-platform one-line installers (`scripts/install.sh`, `scripts/install.ps1`) with SHA-256 verification and `uv`/`pipx`/venv support
- [x] Automated tag-driven GitHub Release pipeline (`.github/workflows/release.yml`) and unit coverage (`tests/unit/test_packaging_and_setup.py`)
- [x] Updated `README.md`, `docs/agents/SETUP.md`, and `CHANGELOG.md` for `v1.2.0`

## Automatic Agent Setup, `npx` Launcher & Clean Uninstall (v1.2.1)
- [x] Added root `package.json` and `bin/forge-mentor.mjs` zero-dependency `npx` launcher (`npx -y github:simoncao2000/FORGE` + `uninstall`) and optional `publish-npm` release job
- [x] Added `services/core/forge_core/agent_setup.py`, `forge setup`, `forge uninstall` (dry-run default, `--yes`, `--agents-only`, `--purge-data`, `--remove-runners`), and `forge skill --uninstall`
- [x] Updated `scripts/install.sh` and `scripts/install.ps1` to auto-configure detected agents (`FORGE_NO_SETUP=1` opts out, `FORGE_WITH_RUNNERS=1` builds runners)
- [x] Added `scripts/uninstall.sh` and `scripts/uninstall.ps1` for one-line disconnect and package removal

## Blocked / Environment Notes
- All 32 conformance gates (`A01`–`A32`) run locally with zero external API keys required when Docker + pinned runner images are present.
- Windows runtime execution was not tested on a native Windows host (path handling uses `pathlib.Path` + `PurePosixPath` cross-platform helpers).

## Known issues

- Pre-existing: the Postgres RLS runner echoes some stderr from the isolated container into run excerpts. Not changed by the curriculum integrity fixes.
