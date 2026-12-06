# FORGE — Adaptive Engineering Mentor (v1)

Local-first engineering mentor pairing a deterministic Bayesian Knowledge Tracing (BKT) and spaced-review engine with isolated container labs, read-only Git repository indexing, cited portfolio exports, and a keyboard-accessible React web UI and CLI.

## Requirements & Toolchain

- **Python:** 3.13 (`/Users/sonminhnguyen/Documents/programming/forge/.venv/bin/python`, SQLite3 with FTS5)
- **Web UI:** Node v26+ and `pnpm` (`apps/web/`)
- **Container Isolation:** Docker daemon with `--network=none` and non-root execution (`forge-runner-polyglot:v1`, `forge-runner-rust:v1`, `postgres:16`)
- **Platforms:** macOS (Apple Silicon verified) and Windows (`pathlib.Path` + `PurePosixPath` repo paths, `FORGE_HOME` / `%LOCALAPPDATA%\forge`)

## Setup

### 1. Python Environment & CLI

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

### 2. Isolated Lab Runner Images

```bash
./.venv/bin/python scripts/setup_runners.py
docker pull postgres:16
```

If Docker or the pinned runner images are unavailable, FORGE fails closed on executable labs (`ExecutionUnavailableError`) and allows manual unverified fallback rather than unsandboxed execution.

### 3. Web UI Build (`apps/web/`)

```bash
cd apps/web
pnpm install
pnpm typecheck
pnpm test --run
pnpm build
```

When `apps/web/dist` exists, `forge serve` serves the SPA directly from `http://127.0.0.1:8420`.

## Quickstart & CLI Contract

```bash
forge init
forge doctor
forge serve --host 127.0.0.1 --port 8420
```

Supported CLI operations (`SPEC.md` §10.2):

- `forge init` — Initialize database schema, default config (`forge.example.yaml` schema), learner profile, and 8 curriculum packs (`50` skills).
- `forge serve [--host 127.0.0.1 --port 8420]` — Loopback-only FastAPI + static SPA server with `X-Forge-CSRF` and `X-Forge-Session` protection.
- `forge doctor [--json]` — Inspect Python, SQLite FTS5, Docker isolation & digests, toolchains, data dir, and provider status (never prints secrets).
- `forge project add <path> [--alias <name>] [--ticket <text>]` / `forge project refresh <id>` — Read-only repository snapshot excluding `.env*`, `*.pem`, `*.key`, external symlinks, and build artifacts.
- `forge learn --topic <skill_id> [--minutes 30]` — Start a focused learning session (`diagnose -> teach -> predict -> practice -> feedback -> transfer -> schedule`).
- `forge mission [--minutes 60] [--project <id>] [--override-blocked]` — Compute deterministic budgeted daily plan.
- `forge review [--due]` — List spaced reviews (`[1, 3, 7, 14, 30]` local calendar days via `ZoneInfo`).
- `forge interview --project <id> [--minutes 20]` — Start an independent mock interview with AI hints and answer retrieval disabled.
- `forge handoff <project-id> [--ticket <text>] --out handoff.md` — Export Markdown implementation contract for external coding agents.
- `forge import-diff <project-id> --commit <sha> [--report <text>]` — Import external commit diff read-only and generate guided review + transfer challenge.
- `forge evidence export [--project <id>] --out case-study.md [--format md|json]` — Export cited, secret-redacted portfolio evidence.
- `forge backup --out backup.db` / `forge restore --in backup.db --yes` — Atomic SQLite backup and integrity-checked restore.
- `forge delete [--project <id>] [--skill <id>] [--all] --yes` — Scoped deletion with deterministic view replay.
- `forge verify [--json]` — Execute conformance gates `A01`–`A32` and report `PASSED`, `FAILED`, or `BLOCKED` honestly.

## Configuration & Privacy Defaults

See [forge.example.yaml](file:///Users/sonminhnguyen/Documents/programming/forge/forge.example.yaml). Remote providers default to `active: null` and `consent_granted: false`. Never place API keys or tokens in `config.yaml`, exports, or `model_calls`; supply credentials via environment variables (`api_key_env`) only after explicit provider consent.

## Out of Scope (V2 Candidates)

Excluded from FORGE v1 (`SPEC.md` §16): trained logistic learner-model shadow experiment (§7.4), IDE extensions, live external agent auto-launch or Jira/Notion sync, local vector embeddings/DBs, additional cloud provisioning, and FSRS schedulers.

## Key Documentation

- [SPEC.md](file:///Users/sonminhnguyen/Documents/programming/forge/SPEC.md)
- [Architecture Overview](file:///Users/sonminhnguyen/Documents/programming/forge/docs/architecture/overview.md)
- [Threat Model](file:///Users/sonminhnguyen/Documents/programming/forge/docs/security/threat_model.md)
- [Traceability Matrix (A01–A32)](file:///Users/sonminhnguyen/Documents/programming/forge/docs/evaluation/traceability_matrix.md)
- [Performance Report (A31)](file:///Users/sonminhnguyen/Documents/programming/forge/docs/evaluation/performance_report.md)
- [ADR-001: Modular Monolith & Event Ledger](file:///Users/sonminhnguyen/Documents/programming/forge/docs/decisions/001-modular-monolith-and-event-ledger.md)
- [ADR-002: Isolated Black-Box Runner & BKT Policy](file:///Users/sonminhnguyen/Documents/programming/forge/docs/decisions/002-isolated-blackbox-runner-and-bkt-policy.md)
