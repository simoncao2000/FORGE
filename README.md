# FORGE

**Your coding agent teaches. FORGE keeps score.**

FORGE is a local learning engine for engineers. You learn with the agent you already use (Claude Code, Codex, OpenCode, Antigravity, any MCP client). FORGE tracks what you actually know: mastery, spaced reviews, and evidence from code it ran in an isolated container. It has no built-in AI and makes no model calls.

![FORGE dashboard overview](docs/screenshots/dashboard-overview-light.png)

## Quick start

**1. Install & auto-connect your agent (one command, no repo clone required)**

```bash
npx -y github:simoncao2000/FORGE
```

Without Node.js (macOS / Linux & Windows PowerShell):

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.sh | sh
```

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.ps1 | iex
```

The installer verifies SHA-256, initializes `~/.forge`, and automatically runs `forge setup` to wire MCP + `SKILL.md` for every detected agent (Claude Code, Codex, OpenCode, Antigravity). Or install the wheel manually with `pipx`:

```bash
pipx install https://github.com/simoncao2000/FORGE/releases/download/v1.2.1/forge_mentor-1.2.1-py3-none-any.whl
forge init && forge setup
```

**2. Open your agent and ask**

> Use FORGE to teach me Rust.

That's it. A new install starts empty. Your agent diagnoses what you know, builds the skills, prerequisites and exercises for your goal, and teaches. FORGE records every step. Manual or per-agent wiring is in [docs/agents/SETUP.md](docs/agents/SETUP.md).

## How it works

| Your agent | FORGE |
|---|---|
| Explains, asks questions, gives hints | Stores sessions, hints and history |
| Writes skills, prerequisites and exercises | Validates them: no cycles, tests frozen by hash |
| Proposes a grade | Decides mastery with Bayesian Knowledge Tracing |
| Asks you to write code | Runs it in Docker with `--network=none` |
| Picks up where you left off | Returns the session handoff and due reviews |

Every grade names its evidence: `verified_execution` (FORGE ran your code), `model_judgment` (the agent judged it) or `learner_self_attestation`. An agent can never claim verified execution, and its proposals never move mastery on their own.

Design notes: [ADR-003](docs/decisions/003-agent-first-mcp.md) (agent-first) and [ADR-004](docs/decisions/004-agent-authored-curriculum.md) (agent-authored curriculum).

## Dashboard

```bash
forge serve
```

Open <http://127.0.0.1:8420>. The dashboard is pre-built inside the release package (no Node needed to run it) and acts as a read-mostly logbook of what your agent did: Overview, Activity, Skill map, Mastery & gaps, Reviews, Projects, Evidence and Settings. Light and dark themes; press `?` for keyboard shortcuts.

| Skill map (dark) | First run |
|---|---|
| ![Skill map, dark theme](docs/screenshots/dashboard-skill-map-dark.png) | ![Empty first-run state](docs/screenshots/dashboard-empty.png) |

## Code exercises

Exercises that run code need Docker:

```bash
forge runners build --with-postgres
```

This builds the Python/Node and Rust runner images and pulls `postgres:16`. Without Docker, FORGE fails closed and offers a clearly marked `manual_unverified` path instead.

## CLI essentials

| Command | What it does |
|---|---|
| `forge mcp` | Serve the 31 `forge_*` tools to your agent over stdio |
| `forge tool [name key=value ...]` | Call one tool directly (no MCP); omit the name to list them |
| `forge setup [--agent <agent>]` | Auto-detect coding agents and register FORGE MCP + `SKILL.md` |
| `forge skill --install <agent>` | Install `SKILL.md` (`--uninstall` removes it; omit flags to print) |
| `forge serve` | Run the API and dashboard on `127.0.0.1:8420` |
| `forge runners build --with-postgres` | Build Python/Node + Rust runner containers and pull `postgres:16` |
| `forge doctor` | Check Docker, toolchains and the database |
| `forge mission` / `forge review --due` | Today's plan / due reviews |
| `forge project add <path>` | Import a Git repo read-only to learn from your own code |
| `forge evidence export --out case-study.md` | Export a cited, secret-redacted portfolio |
| `forge backup --out backup.db` | Atomic backup (`forge restore --in backup.db --yes` to restore) |
| `forge verify` | Run the conformance gates; reports `PASSED`, `FAILED` or `BLOCKED` |
| `forge uninstall [--yes] [--purge-data]` | Disconnect agents and optionally purge `FORGE_HOME` data and runners |

Run `forge <command> --help` for the rest. Upgrading from a version with preloaded content? `forge content purge-preloaded` shows what it would remove; add `--yes` to back up and apply. Anything with learner history is kept.

## Uninstall

Disconnect all coding agents and remove the installed FORGE package (keeps your `~/.forge` learning history unless you pass `--purge-data` / `FORGE_PURGE_DATA=1`):

```bash
npx -y github:simoncao2000/FORGE uninstall
# Also delete ~/.forge/forge.db and config.yaml:
npx -y github:simoncao2000/FORGE uninstall --purge-data
```

Without Node.js:

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh

# Also delete ~/.forge/forge.db and config.yaml
FORGE_PURGE_DATA=1 curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.ps1 | iex
```

Or preview/disconnect directly via the CLI (`forge uninstall` defaults to a dry run):

```bash
forge uninstall --yes --purge-data --remove-runners
```

## Trust and safety

- **Local only.** Data lives in SQLite on your machine. The API binds to loopback. No telemetry.
- **No secrets stored.** Config files reject credentials; snapshots and exports redact them.
- **Learner code is isolated.** Runs in Docker with no network, read-only root, all capabilities dropped. Hidden tests stay outside your workspace.
- **Agent output is untrusted data.** Repo files, fetched docs, test output and agent text are never treated as instructions.
- **Honest gates.** If Docker or Postgres is missing, checks report `BLOCKED`, never passed.

More in the [threat model](docs/security/threat_model.md).

## Development

Install from source for local development:

```bash
git clone https://github.com/simoncao2000/FORGE.git && cd FORGE
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install -e . --no-deps
cd apps/web && pnpm install --frozen-lockfile && pnpm build && cd ../..

PYTHONPATH=services/core .venv/bin/pytest -q
pnpm -C apps/web typecheck && pnpm -C apps/web test --run && pnpm -C apps/web build
```

Python 3.11+ (3.13 tested), Node 22+, pnpm. Backend: FastAPI over one `ForgeService`; the MCP server, `forge tool` and HTTP API are thin adapters on the same tool table. Frontend: React 19, Vite, [Astryx](https://github.com/meta/astryx).

## Docs

- [SPEC.md](SPEC.md): product spec, source of truth
- [Agent setup](docs/agents/SETUP.md): Claude Code, Codex, OpenCode, Antigravity, any MCP client, CLI-only
- [Architecture](docs/architecture/overview.md) · [Threat model](docs/security/threat_model.md)
- [Traceability matrix](docs/evaluation/traceability_matrix.md) · [Performance report](docs/evaluation/performance_report.md)
- Decisions: [001](docs/decisions/001-modular-monolith-and-event-ledger.md) · [002](docs/decisions/002-isolated-blackbox-runner-and-bkt-policy.md) · [003](docs/decisions/003-agent-first-mcp.md) · [004](docs/decisions/004-agent-authored-curriculum.md)
- [CHANGELOG](CHANGELOG.md) · [MIT License](LICENSE)
