# FORGE — Adaptive Engineering Mentor

[![CI](https://github.com/simoncao2000/FORGE/actions/workflows/ci.yml/badge.svg)](https://github.com/simoncao2000/FORGE/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![TypeScript + React](https://img.shields.io/badge/ui-React%2019%20%2B%20TypeScript-3178C6.svg)](apps/web/package.json)

Local-first adaptive engineering mentor driven by the coding agent you already use. Your agent (Claude Code, Codex, Antigravity, OpenCode, any MCP client) teaches; FORGE validates and decides. A deterministic Bayesian Knowledge Tracing (BKT), spaced-review, and evidence-policy engine controls mastery progression, isolated runners verify code, and every grade names its evidence source. No API key is needed inside FORGE.

## Use with your coding agent

```bash
claude mcp add --scope user forge -- "$PWD/.venv/bin/forge" mcp
mkdir -p ~/.claude/skills/forge && cp skills/forge/SKILL.md ~/.claude/skills/forge/
```

Then ask your agent to teach you a skill. Setup for Codex, Antigravity, OpenCode, generic MCP clients and a CLI-only fallback (`forge tool <name> key=value ...`) is in [docs/agents/SETUP.md](docs/agents/SETUP.md). The design is recorded in [ADR-003](docs/decisions/003-agent-first-mcp.md).

## Architecture

```text
Coding agent -> stdio MCP (forge mcp) / CLI (forge tool) -> ForgeService
React companion dashboard (apps/web) -> Loopback FastAPI + CSRF/Session Middleware -> ForgeService
      -> Curriculum DAG & 8 Content Packs (50 skills)
      -> Deterministic BKT + Mastery Policy + ZoneInfo Spaced Scheduler
      -> FTS5 SourceIndex (SSRF-safe opt-in fetch) + optional ProviderGateway (in-app tutor)
      -> Read-Only Git Snapshot Indexer, Handoff & Diff-Import Workflow
      -> TrustedTestController -> Isolated Docker Runners (--network=none)
      -> SQLite (WAL + FTS5) + Append-Only Evidence Ledger
```

## Product Surfaces & Curriculum

| Surface | Capability |
|---|---|
| **Mission Home** | 15/30/60/90-minute budgeted plan, separate project vs mastery meters, due reviews, ranked task rationales |
| **Skill Atlas** | Interactive keyboard-accessible prerequisite DAG + searchable list, track filters, BKT history & calibration disclaimer |
| **Project Lab** | Read-only Git snapshot import, skill-map hypotheses, progressive hints (`H0`–`H4`), isolated runner, handoff & diff import |
| **Interview Arena** | Timed or untimed independent mock interviews with AI hints disabled and execution vs rubric breakdown |
| **Evidence Journal** | Chronological event ledger, Section 14 metrics, interactive ML Learning Lab (`synthetic=true`), cited Markdown/JSON export |

**Included v1 Curriculum Packs (`content/packs/`):**
`01_fundamentals` · `02_backend_supabase` (PostgreSQL RLS) · `03_aws` (simulated IAM/S3) · `04_rust` · `05_pdfium_systems` (simulator + optional `pypdfium2`) · `06_ml_llm` · `07_frontend_perf` · `08_interviews_ownership`

## Setup

### 1. Python Backend & CLI

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.lock
./.venv/bin/pip install -e . --no-deps
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\pip.exe install -e . --no-deps
```

### 2. Isolated Lab Runners (Docker)

```bash
./.venv/bin/python scripts/setup_runners.py
docker pull postgres:16
```

Builds `forge-runner-polyglot:v1` (Python 3.12, NumPy, scikit-learn, `pypdfium2`, Node 22, `tsx`) and `forge-runner-rust:v1` (Rust/Cargo), executing untrusted submissions with `--network=none --read-only --cap-drop=ALL --user 10001:10001`. When Docker is unavailable, FORGE fails closed (`ExecutionUnavailableError`) and offers explicit `manual_unverified` fallback.

### 3. Web UI (`apps/web/`)

```bash
cd apps/web
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test --run
pnpm build
```

When `apps/web/dist` is built, `forge serve` serves the SPA directly alongside the API on `http://127.0.0.1:8420`.

## CLI Reference

```bash
forge init
forge doctor
forge serve --host 127.0.0.1 --port 8420
```

- `forge project add <path> [--alias <name>]` / `forge project refresh <id>` — Read-only Git snapshot excluding `.env*`, `*.pem`, `*.key`, external symlinks, and build artifacts.
- `forge learn --topic <skill_id> [--minutes 30]` — Start a learning session (`diagnose -> teach -> predict -> practice -> feedback -> transfer -> schedule`).
- `forge mission [--minutes 60] [--project <id>] [--override-blocked]` — Compute deterministic daily plan.
- `forge review [--due]` — List calendar-based spaced reviews (`[1, 3, 7, 14, 30]` days).
- `forge interview --project <id> [--minutes 20]` — Start an independent mock interview.
- `forge handoff <project-id> [--ticket <text>] --out handoff.md` — Export Markdown agent handoff contract.
- `forge import-diff <project-id> --commit <sha>` — Import external commit diff read-only and generate a transfer task.
- `forge evidence export [--project <id>] --out case-study.md [--format md|json]` — Export cited, secret-redacted portfolio evidence.
- `forge backup --out backup.db` / `forge restore --in backup.db --yes` — Atomic SQLite backup and integrity-checked restore.
- `forge delete [--project <id>] [--skill <id>] [--all] --yes` — Scoped deletion with deterministic view replay.
- `forge verify [--json]` — Run `A01`–`A32` conformance gates and report `PASSED`, `FAILED`, or `BLOCKED` honestly.
- `forge mcp` — Serve the 24 `forge_*` agent tools over stdio MCP.
- `forge tool [<name> key=value ...]` — Call one agent tool directly with JSON output; omit the name to list tools.

## Security, Privacy & Scope

- **Offline-first & zero stored secrets:** Default [forge.example.yaml](forge.example.yaml) sets `providers.active: null`, `consent_granted: false`, and `telemetry: false`. Credentials are read only from environment variables (`api_key_env`), never stored in config files, exports, or `model_calls`.
- **Untrusted input boundaries:** Repository files, fetched docs, test `stdout`, and LLM outputs are framed as untrusted data. Black-box container suites are evaluated on the host outside `/workspace` so forged `stdout` cannot pass tests.
- **V2 exclusions (`SPEC.md` §16):** Trained logistic KT experiment (§7.4), IDE extensions, live agent auto-launch, Jira/Notion integrations, vector DBs, and FSRS schedulers are excluded from v1.

## Verification Status

Latest verified release run on macOS arm64 (Python 3.13.13, Docker 28.4.0):
- `pytest -q`: `95 passed, 1 skipped` (`test_a02_live_provider_smoke` blocked without `FORGE_LIVE_PROVIDER_TEST=1` and API credentials).
- `apps/web` (`pnpm typecheck && pnpm test --run && pnpm build`): `0` TS errors, `5 passed` (`A32` keyboard/ARIA accessibility tests).
- `forge verify`: `31 PASSED, 0 FAILED, 1 BLOCKED` across `A01`–`A32`.
- `scripts/measure_perf.py` (`A31`): `2.13s` live server cold start (`< 10s`), `133.7 MiB` idle RSS (`< 1024 MiB`), `0.0053s` 1,000-skill plan (`< 1s`).

## Documentation

- [SPEC.md](SPEC.md) · [CHANGELOG.md](CHANGELOG.md) · [LICENSE](LICENSE)
- [Architecture Overview](docs/architecture/overview.md) · [Threat Model](docs/security/threat_model.md)
- [Traceability Matrix (A01–A32)](docs/evaluation/traceability_matrix.md) · [Performance Report (A31)](docs/evaluation/performance_report.md)
- [ADR-001: Modular Monolith & Event Ledger](docs/decisions/001-modular-monolith-and-event-ledger.md) · [ADR-002: Isolated Black-Box Runner & BKT Policy](docs/decisions/002-isolated-blackbox-runner-and-bkt-policy.md)
