#!/usr/bin/env sh
# Uninstaller for FORGE (macOS & Linux, no root/sudo required).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh
#   FORGE_PURGE_DATA=1 curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.sh | sh
set -eu

FORGE_INSTALL_DIR="${FORGE_INSTALL_DIR:-$HOME/.forge}"
FORGE_HOME="${FORGE_HOME:-$FORGE_INSTALL_DIR}"
FORGE_BIN_DIR="${FORGE_BIN_DIR:-$HOME/.local/bin}"
FORGE_PURGE_DATA="${FORGE_PURGE_DATA:-0}"
FORGE_REMOVE_RUNNERS="${FORGE_REMOVE_RUNNERS:-0}"

say() {
    printf '[forge] %s\n' "$*"
}

die() {
    printf '[forge] ERROR: %s\n' "$*" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --purge-data)
            FORGE_PURGE_DATA="1"
            ;;
        --remove-runners)
            FORGE_REMOVE_RUNNERS="1"
            ;;
        -h|--help)
            cat <<'EOF'
Usage: uninstall.sh [--purge-data] [--remove-runners]

Disconnects FORGE from coding agents (MCP + SKILL.md) and removes the installed forge-mentor package.
Learner data in FORGE_HOME is preserved by default unless --purge-data or FORGE_PURGE_DATA=1 is set.
EOF
            exit 0
            ;;
        *)
            die "Unknown option: $1 (supported: --purge-data, --remove-runners)"
            ;;
    esac
    shift
done

FORGE_BIN=""
if command -v forge >/dev/null 2>&1; then
    FORGE_BIN="$(command -v forge)"
elif [ -x "$FORGE_BIN_DIR/forge" ]; then
    FORGE_BIN="$FORGE_BIN_DIR/forge"
elif [ -x "$FORGE_INSTALL_DIR/venv/bin/forge" ]; then
    FORGE_BIN="$FORGE_INSTALL_DIR/venv/bin/forge"
fi

if [ -n "$FORGE_BIN" ]; then
    say "Disconnecting FORGE from coding agents via ${FORGE_BIN}..."
    set -- "$FORGE_BIN" --home "$FORGE_HOME" uninstall --yes --agents-only
    if [ "$FORGE_PURGE_DATA" = "1" ]; then
        set -- "$@" --purge-data
    fi
    if [ "$FORGE_REMOVE_RUNNERS" = "1" ]; then
        set -- "$@" --remove-runners
    fi
    "$@" || say "Agent disconnect completed with warnings; continuing package cleanup."
else
    say "forge binary not found; cleaning up known skill files and agent registrations..."
    for rel in \
        ".claude/skills/forge/SKILL.md" \
        ".codex/skills/forge/SKILL.md" \
        ".config/opencode/skills/forge/SKILL.md" \
        ".gemini/antigravity/skills/forge/SKILL.md"
    do
        target="$HOME/$rel"
        if [ -f "$target" ]; then
            rm -f "$target"
            rmdir "$(dirname "$target")" 2>/dev/null || true
            say "Removed $target"
        fi
    done
    if command -v claude >/dev/null 2>&1; then
        claude mcp remove --scope user forge >/dev/null 2>&1 || true
    fi
    if command -v codex >/dev/null 2>&1; then
        codex mcp remove forge >/dev/null 2>&1 || true
    fi
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$HOME" <<'PY' >/dev/null 2>&1 || true
import json, os, stat, sys
from pathlib import Path

home = Path(sys.argv[1])
targets = [
    (home / ".config" / "opencode" / "opencode.json", "mcp"),
    (home / ".gemini" / "antigravity" / "mcp_config.json", "mcpServers"),
]
for path, section in targets:
    if not path.is_file():
        continue
    mode = stat.S_IMODE(path.stat().st_mode)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get(section), dict) and "forge" in data[section]:
        del data[section]["forge"]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
PY
    fi
    if [ "$FORGE_PURGE_DATA" = "1" ]; then
        rm -f \
            "$FORGE_HOME/forge.db" \
            "$FORGE_HOME/forge.db-wal" \
            "$FORGE_HOME/forge.db-shm" \
            "$FORGE_HOME/config.yaml"
    fi
    if [ "$FORGE_REMOVE_RUNNERS" = "1" ] && command -v docker >/dev/null 2>&1; then
        docker image rm -f forge-runner-polyglot:v1 forge-runner-rust:v1 >/dev/null 2>&1 || true
    fi
fi

REMOVED_PKG="no"
if command -v uv >/dev/null 2>&1; then
    if uv tool list 2>/dev/null | grep -Eq '(^|[[:space:]])forge-mentor([[:space:]]|$)'; then
        say "Removing uv tool forge-mentor..."
        uv tool uninstall forge-mentor && REMOVED_PKG="yes"
    fi
fi

if command -v pipx >/dev/null 2>&1; then
    if pipx list --short 2>/dev/null | grep -Eq '^forge-mentor([[:space:]]|$)' || pipx list 2>/dev/null | grep -q 'forge-mentor'; then
        say "Removing pipx package forge-mentor..."
        pipx uninstall forge-mentor && REMOVED_PKG="yes"
    fi
fi

BIN_LINK="$FORGE_BIN_DIR/forge"
if [ -L "$BIN_LINK" ]; then
    LINK_TARGET="$(readlink "$BIN_LINK" 2>/dev/null || true)"
    case "$LINK_TARGET" in
        "$FORGE_INSTALL_DIR/venv/"*)
            rm -f "$BIN_LINK"
            REMOVED_PKG="yes"
            say "Removed symlink $BIN_LINK"
            ;;
    esac
fi

if [ -d "$FORGE_INSTALL_DIR/venv" ]; then
    rm -rf "$FORGE_INSTALL_DIR/venv"
    REMOVED_PKG="yes"
    say "Removed $FORGE_INSTALL_DIR/venv"
fi

if [ -d "$FORGE_INSTALL_DIR" ]; then
    rmdir "$FORGE_INSTALL_DIR" 2>/dev/null || true
fi

if [ -d "$FORGE_HOME" ] && [ "$FORGE_PURGE_DATA" = "1" ]; then
    rmdir "$FORGE_HOME" 2>/dev/null || true
fi

printf '\n'
if [ "$REMOVED_PKG" = "yes" ]; then
    say "FORGE package removed and agents disconnected."
else
    say "Agents disconnected (no installer-managed forge-mentor package remained)."
fi

if [ "$FORGE_PURGE_DATA" = "1" ]; then
    say "Learner data purged from ${FORGE_HOME}."
elif [ -e "$FORGE_HOME/forge.db" ] || [ -e "$FORGE_HOME/config.yaml" ]; then
    say "Learner data preserved at ${FORGE_HOME} (re-run with FORGE_PURGE_DATA=1 to delete it)."
fi
