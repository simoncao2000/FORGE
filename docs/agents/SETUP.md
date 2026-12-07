# Connect a coding agent to FORGE

FORGE runs as a local stdio MCP server: `forge mcp`. New installs start empty (`0` skills, `0` exercises). Your agent diagnoses goals, authors skills, prerequisites, exercises, and learning objectives through FORGE tools, and teaches; FORGE validates and stores progress, hints, evidence, mastery, and reviews in `FORGE_HOME` (default `~/.forge`; `%LOCALAPPDATA%\forge` on Windows). FORGE has no built-in LLM integration, so it needs no model credentials or configuration.

The one-line installer sets up FORGE and automatically runs `forge setup`, which detects installed agents (Claude Code, Codex, OpenCode, Antigravity) and registers both MCP and [`skills/forge/SKILL.md`](../../skills/forge/SKILL.md).

One-command install via `npx` (macOS / Linux / Windows):

```bash
npx -y github:simoncao2000/FORGE
```

Or without Node.js:

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.ps1 | iex
```

To re-run automatic wiring or target one agent after installing manually:

```bash
forge setup
forge setup --agent claude-code --agent opencode
```

Or from a local source checkout:

```bash
cd /path/to/forge
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock   # includes the `mcp` SDK
.venv/bin/pip install -e . --no-deps                   # provides the `forge` entrypoint
.venv/bin/forge init
.venv/bin/forge setup
```

Below, `FORGE` means the absolute path to your `forge` binary (`$(command -v forge)` after the one-line install, or `/Users/me/forge/.venv/bin/forge` / `C:\forge\.venv\Scripts\forge.exe` from source). Set `FORGE_HOME` in the server environment only if you want a non-default data directory.

To configure individual agents manually (or skip auto-setup with `FORGE_NO_SETUP=1`), use `forge skill --install <agent>` and the per-agent instructions below:

## Claude Code — verified locally

```bash
claude mcp add --scope user forge -- FORGE mcp
claude mcp list                      # expect: forge: ... - ✔ Connected
forge skill --install claude-code
```

Verified with Claude Code 2.1.336: `claude mcp add --scope local` in a temporary directory, `claude mcp list` reported `✔ Connected`, then the entry was removed.

## Codex — config verified locally, live tool call not verified

```bash
codex mcp add forge -- FORGE mcp
```

or add to `~/.codex/config.toml`:

```toml
[mcp_servers.forge]
command = "FORGE"
args = ["mcp"]
```

Copy the skill to wherever your Codex setup loads skills, or paste it into `AGENTS.md`. Verified with codex-cli 0.173.0 against a temporary `CODEX_HOME`: `codex mcp add` wrote the block above and `codex mcp list` showed it enabled. A model session calling the tools was not run.

## OpenCode — verified locally

`opencode.json` in your project (or your global OpenCode config):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "forge": { "type": "local", "command": ["FORGE", "mcp"], "enabled": true }
  }
}
```

Verified with OpenCode 2.4.4: `OPENCODE_CONFIG=./opencode.json opencode mcp list` reported `✓ forge connected`. Add the skill text to your OpenCode agent instructions.

## Antigravity — documented, not verified

Add to `~/.gemini/antigravity/mcp_config.json`:

```json
{ "mcpServers": { "forge": { "command": "FORGE", "args": ["mcp"] } } }
```

Copy the skill to `~/.gemini/antigravity/skills/forge/SKILL.md`. The Antigravity CLI has no MCP listing command, so this was not exercised.

## Any other MCP client — documented, not verified

Configure a stdio server with command `FORGE` and argument `mcp` (or `python -m forge_core.mcp` with `services/core` on `PYTHONPATH`). The server advertises 31 `forge_*` tools with JSON schemas and usage instructions. The protocol path itself is covered by `tests/integration/test_mcp_stdio.py`, which drives the server over real stdio with the official MCP client.

## CLI-only fallback — verified locally

Agents without MCP can call the same tools through the shell:

```bash
forge tool                                                  # list tools
forge tool forge_upsert_skill agent_client=my-agent skill_id=go.context title="Go Context" description="Deadlines and cancellation" track=go
forge tool forge_get_mission minutes=30
forge tool forge_start_session agent_client=my-agent topic=go.context
forge tool forge_request_hint agent_client=my-agent attempt_id=att-123 level=H1
```

String-typed parameters keep their literal text (`context_summary=42` stays `"42"`); structured/typed parameters parse as JSON (`budget_minutes=20`, `criteria='[{"criterion_id":"c1","passed":true}]'`). Output is JSON. Exit codes: 0 success, 1 FORGE rejected the call, 2 invalid arguments.

## Companion web dashboard

`forge serve` runs the local web dashboard over the same `FORGE_HOME` database so you can inspect mastery, skill graphs, projects, reviews, and evidence alongside your agent session. FORGE has no in-app tutor; teaching happens in your connected coding agent.

## Uninstall / Disconnect

Preview what will be disconnected before touching anything:

```bash
forge uninstall
```

Disconnect agent MCP entries and `SKILL.md` files (preserving `~/.forge/forge.db`), or remove everything including the installed package:

```bash
forge uninstall --yes --agents-only
npx -y github:simoncao2000/FORGE uninstall
npx -y github:simoncao2000/FORGE uninstall --purge-data --remove-runners
```

Or without Node.js:

```bash
curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh
FORGE_PURGE_DATA=1 FORGE_REMOVE_RUNNERS=1 curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.ps1 | iex
```
