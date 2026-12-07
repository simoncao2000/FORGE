#!/usr/bin/env sh
# One-line installer for FORGE (macOS & Linux, no root/sudo required).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.sh | sh
set -eu

FORGE_REPO="${FORGE_REPO:-simoncao2000/FORGE}"
FORGE_VERSION="${FORGE_VERSION:-latest}"
FORGE_INSTALL_DIR="${FORGE_INSTALL_DIR:-$HOME/.forge}"
FORGE_BIN_DIR="${FORGE_BIN_DIR:-$HOME/.local/bin}"
FORGE_INSTALL_METHOD="${FORGE_INSTALL_METHOD:-auto}"
FORGE_WHEEL_PATH="${FORGE_WHEEL_PATH:-}"
FORGE_NO_INIT="${FORGE_NO_INIT:-0}"
FORGE_NO_SETUP="${FORGE_NO_SETUP:-0}"
FORGE_WITH_RUNNERS="${FORGE_WITH_RUNNERS:-0}"

say() {
    printf '[forge] %s\n' "$*"
}

die() {
    printf '[forge] ERROR: %s\n' "$*" >&2
    exit 1
}

find_python() {
    for candidate in python3 python3.13 python3.12 python3.11 python; do
        if command -v "$candidate" >/dev/null 2>&1; then
            if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>/dev/null; then
                command -v "$candidate"
                return 0
            fi
        fi
    done
    return 1
}

PYTHON_BIN="$(find_python)" || die "Python 3.11 or newer is required on PATH."

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/forge-install.XXXXXX")"
cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT INT TERM

if [ -n "$FORGE_WHEEL_PATH" ]; then
    [ -f "$FORGE_WHEEL_PATH" ] || die "FORGE_WHEEL_PATH not found: $FORGE_WHEEL_PATH"
    WHEEL_FILE="$FORGE_WHEEL_PATH"
    say "Using local wheel: $WHEEL_FILE"
else
    command -v curl >/dev/null 2>&1 || die "curl is required to download FORGE releases."
    if [ "$FORGE_VERSION" = "latest" ]; then
        API_URL="https://api.github.com/repos/${FORGE_REPO}/releases/latest"
    else
        API_URL="https://api.github.com/repos/${FORGE_REPO}/releases/tags/${FORGE_VERSION}"
    fi

    say "Fetching release metadata (${FORGE_VERSION}) from ${FORGE_REPO}..."
    RELEASE_JSON="$TMP_DIR/release.json"
    curl -fsSL -H "Accept: application/vnd.github+json" "$API_URL" -o "$RELEASE_JSON" \
        || die "Could not fetch release metadata from $API_URL"

    URLS="$("$PYTHON_BIN" - "$RELEASE_JSON" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    data = json.load(fh)
assets = data.get("assets", [])
wheel_url = next((a["browser_download_url"] for a in assets if a.get("name", "").endswith(".whl")), "")
sums_url = next((a["browser_download_url"] for a in assets if a.get("name") == "SHA256SUMS.txt"), "")
tag = data.get("tag_name", "")
if not wheel_url:
    raise SystemExit("No .whl asset found in GitHub release.")
print(tag)
print(wheel_url)
print(sums_url)
PY
)"
    TAG_NAME="$(printf '%s\n' "$URLS" | sed -n '1p')"
    WHEEL_URL="$(printf '%s\n' "$URLS" | sed -n '2p')"
    SUMS_URL="$(printf '%s\n' "$URLS" | sed -n '3p')"
    WHEEL_NAME="${WHEEL_URL##*/}"
    WHEEL_FILE="$TMP_DIR/$WHEEL_NAME"

    say "Downloading ${WHEEL_NAME} (${TAG_NAME})..."
    curl -fsSL "$WHEEL_URL" -o "$WHEEL_FILE" || die "Failed to download $WHEEL_URL"

    if [ -n "$SUMS_URL" ]; then
        SUMS_FILE="$TMP_DIR/SHA256SUMS.txt"
        curl -fsSL "$SUMS_URL" -o "$SUMS_FILE" || die "Failed to download $SUMS_URL"
        "$PYTHON_BIN" - "$WHEEL_FILE" "$SUMS_FILE" <<'PY'
import hashlib, os, sys
wheel_path, sums_path = sys.argv[1], sys.argv[2]
wheel_name = os.path.basename(wheel_path)
expected = None
with open(sums_path, encoding="utf-8") as fh:
    for line in fh:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1] == wheel_name:
            expected = parts[0].lower()
            break
if not expected:
    raise SystemExit(f"Checksum for {wheel_name} missing from SHA256SUMS.txt")
actual = hashlib.sha256(open(wheel_path, "rb").read()).hexdigest().lower()
if actual != expected:
    raise SystemExit(f"SHA-256 mismatch for {wheel_name}: expected {expected}, got {actual}")
PY
        say "Verified SHA-256 checksum."
    fi
fi

METHOD="$FORGE_INSTALL_METHOD"
if [ "$METHOD" = "auto" ]; then
    if command -v uv >/dev/null 2>&1; then
        METHOD="uv"
    elif command -v pipx >/dev/null 2>&1; then
        METHOD="pipx"
    else
        METHOD="venv"
    fi
fi

say "Installing FORGE via ${METHOD}..."
case "$METHOD" in
    uv)
        command -v uv >/dev/null 2>&1 || die "FORGE_INSTALL_METHOD=uv requested, but uv was not found on PATH."
        uv tool install --force "$WHEEL_FILE"
        ;;
    pipx)
        command -v pipx >/dev/null 2>&1 || die "FORGE_INSTALL_METHOD=pipx requested, but pipx was not found on PATH."
        pipx install --force "$WHEEL_FILE"
        ;;
    venv)
        VENV_DIR="$FORGE_INSTALL_DIR/venv"
        if [ ! -x "$VENV_DIR/bin/python" ]; then
            "$PYTHON_BIN" -m venv "$VENV_DIR"
        fi
        "$VENV_DIR/bin/python" -m pip install --upgrade --quiet pip >/dev/null 2>&1 || true
        "$VENV_DIR/bin/python" -m pip install --upgrade --quiet "$WHEEL_FILE"
        mkdir -p "$FORGE_BIN_DIR"
        ln -sf "$VENV_DIR/bin/forge" "$FORGE_BIN_DIR/forge"
        ;;
    *)
        die "Unsupported FORGE_INSTALL_METHOD: $METHOD (use auto, uv, pipx, or venv)"
        ;;
esac

if [ "$METHOD" = "venv" ]; then
    FORGE_BIN="$FORGE_BIN_DIR/forge"
elif command -v forge >/dev/null 2>&1; then
    FORGE_BIN="$(command -v forge)"
elif [ -x "$HOME/.local/bin/forge" ]; then
    FORGE_BIN="$HOME/.local/bin/forge"
else
    FORGE_BIN="$FORGE_BIN_DIR/forge"
fi

[ -x "$FORGE_BIN" ] || die "FORGE binary not found after install ($FORGE_BIN)."

if [ "$FORGE_NO_INIT" != "1" ]; then
    "$FORGE_BIN" init >/dev/null
fi

if [ "$FORGE_NO_SETUP" != "1" ]; then
    if ! "$FORGE_BIN" setup --forge-bin "$FORGE_BIN"; then
        say "Auto-setup encountered a warning; run '${FORGE_BIN} setup' anytime."
    fi
fi

if [ "$FORGE_WITH_RUNNERS" = "1" ]; then
    if ! "$FORGE_BIN" runners build --with-postgres; then
        say "Runner build encountered a warning; run '${FORGE_BIN} runners build --with-postgres' later."
    fi
fi

VERSION_OUT="$("$FORGE_BIN" --version 2>/dev/null || echo "forge")"
say "Installed ${VERSION_OUT} at ${FORGE_BIN}"

case ":${PATH}:" in
    *":${FORGE_BIN_DIR}:"*) ;;
    *)
        if [ "$METHOD" = "venv" ] || [ ! -x "$(command -v forge 2>/dev/null || true)" ]; then
            say "Add to your shell PATH: export PATH=\"${FORGE_BIN_DIR}:\$PATH\""
        fi
        ;;
esac

printf '\nNext steps:\n'
printf '  1. Open your connected agent (Claude Code, Codex, OpenCode, or Antigravity) and ask:\n'
printf '       "Use FORGE to teach me Rust."\n'
printf '     Re-run or target a specific agent anytime:\n'
printf '       "%s" setup\n' "$FORGE_BIN"
printf '  2. Launch the companion dashboard:\n'
printf '       "%s" serve   # opens on http://127.0.0.1:8420\n' "$FORGE_BIN"
printf '  3. (Optional) Enable Docker code verification:\n'
printf '       "%s" runners build --with-postgres\n' "$FORGE_BIN"
printf '  4. Uninstall anytime:\n'
printf '       npx -y github:%s uninstall\n' "$FORGE_REPO"
printf '       curl -fsSL https://raw.githubusercontent.com/%s/main/scripts/uninstall.sh | sh\n' "$FORGE_REPO"
