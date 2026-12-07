"""Agent discovery, MCP wiring, skill management, and clean uninstallation helpers."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from forge_core.config import get_forge_home, resolve_skill_path

SUPPORTED_AGENTS: tuple[str, ...] = ("claude-code", "codex", "opencode", "antigravity")

SKILL_AGENT_PATHS: dict[str, tuple[str, ...]] = {
    "claude-code": (".claude", "skills", "forge", "SKILL.md"),
    "codex": (".codex", "skills", "forge", "SKILL.md"),
    "opencode": (".config", "opencode", "skills", "forge", "SKILL.md"),
    "antigravity": (".gemini", "antigravity", "skills", "forge", "SKILL.md"),
}

_JSON_AGENT_SPECS: dict[str, tuple[tuple[str, ...], str, str | None]] = {
    "opencode": ((".config", "opencode", "opencode.json"), "mcp", "https://opencode.ai/config.json"),
    "antigravity": ((".gemini", "antigravity", "mcp_config.json"), "mcpServers", None),
}

_CLI_AGENT_CMDS: dict[str, str] = {
    "claude-code": "claude",
    "codex": "codex",
}

_FORGE_DATA_FILES: tuple[str, ...] = ("forge.db", "forge.db-wal", "forge.db-shm", "config.yaml")
_RUNNER_IMAGES: tuple[str, ...] = ("forge-runner-polyglot:v1", "forge-runner-rust:v1")
_CLI_ABSENT_MARKERS: tuple[str, ...] = ("not found", "does not exist", "no mcp server", "no such server", "not configured")


def resolve_forge_binary(explicit: str | None = None) -> str:
    """Resolve the forge executable path for MCP configs without dereferencing symlinks."""
    if explicit:
        return str(Path(explicit).expanduser())
    on_path = shutil.which("forge")
    if on_path:
        return on_path
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and Path(argv0).name.lower() in {"forge", "forge.exe"} and Path(argv0).is_file():
        return os.path.abspath(argv0)
    return "forge"


def detect_installed_agents(home: Path | None = None) -> list[str]:
    """Detect supported coding agents present on PATH or under the user home directory."""
    user_home = home or Path.home()
    found: list[str] = []
    checks: tuple[tuple[str, bool], ...] = (
        ("claude-code", shutil.which("claude") is not None or (user_home / ".claude").is_dir()),
        ("codex", shutil.which("codex") is not None or (user_home / ".codex").is_dir()),
        ("opencode", shutil.which("opencode") is not None or (user_home / ".config" / "opencode").is_dir()),
        (
            "antigravity",
            (user_home / ".gemini" / "antigravity").is_dir()
            or shutil.which("antigravity") is not None
            or shutil.which("agy") is not None,
        ),
    )
    for agent, present in checks:
        if present:
            found.append(agent)
    return found


def _normalize_agents(agents: Sequence[str] | None, *, default_detect: bool, home: Path) -> list[str]:
    if not agents:
        return detect_installed_agents(home) if default_detect else list(SUPPORTED_AGENTS)
    selected: list[str] = []
    for raw in agents:
        if raw == "all":
            for candidate in SUPPORTED_AGENTS:
                if candidate not in selected:
                    selected.append(candidate)
            continue
        if raw not in SUPPORTED_AGENTS:
            raise ValueError(f"Unsupported agent '{raw}'. Choose from: {', '.join(SUPPORTED_AGENTS)}, all.")
        if raw not in selected:
            selected.append(raw)
    return selected


def atomic_write_text(dest: Path, content: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text to dest while optionally preserving file permissions."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def install_skill(agent: str, *, home: Path | None = None) -> Path:
    """Install portable FORGE SKILL.md into the given agent's skills directory."""
    if agent not in SKILL_AGENT_PATHS:
        raise ValueError(f"Unsupported agent '{agent}'.")
    skill_path = resolve_skill_path()
    if skill_path is None:
        raise FileNotFoundError("FORGE SKILL.md could not be located in this checkout or installed package.")
    user_home = home or Path.home()
    dest = user_home.joinpath(*SKILL_AGENT_PATHS[agent])
    atomic_write_text(dest, skill_path.read_text(encoding="utf-8"))
    return dest


def uninstall_skill(agent: str, *, home: Path | None = None) -> dict[str, Any]:
    """Remove installed FORGE SKILL.md and clean up its parent directory if empty."""
    if agent not in SKILL_AGENT_PATHS:
        raise ValueError(f"Unsupported agent '{agent}'.")
    user_home = home or Path.home()
    dest = user_home.joinpath(*SKILL_AGENT_PATHS[agent])
    if not dest.is_file():
        return {"path": str(dest), "status": "not_installed"}
    dest.unlink()
    try:
        dest.parent.rmdir()
    except OSError:
        pass
    return {"path": str(dest), "status": "removed"}


def _update_json_config(
    path: Path,
    mutate: Callable[[dict[str, Any]], str],
    *,
    create_if_missing: bool,
) -> dict[str, Any]:
    existing_mode: int | None = None
    if path.exists():
        existing_mode = stat.S_IMODE(path.stat().st_mode)
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {
                "status": "manual_required",
                "path": str(path),
                "detail": "Existing config is invalid JSON; left untouched.",
            }
        if not isinstance(loaded, dict):
            return {
                "status": "manual_required",
                "path": str(path),
                "detail": "Existing config is not a plain JSON object; left untouched.",
            }
        data: dict[str, Any] = dict(loaded)
    elif not create_if_missing:
        return {"status": "not_configured", "path": str(path)}
    else:
        data = {}

    status = mutate(data)
    if status in {"configured", "removed"}:
        atomic_write_text(path, json.dumps(data, indent=2) + "\n", mode=existing_mode)
    return {"status": status, "path": str(path)}


def _inspect_json_entry(path: Path, section_key: str) -> str:
    if not path.exists():
        return "not_configured"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "manual_required"
    if not isinstance(loaded, dict):
        return "manual_required"
    section = loaded.get(section_key)
    if isinstance(section, dict) and "forge" in section:
        return "configured"
    return "not_configured"


def _cli_mcp_commands(agent: str, forge_bin: str | None = None) -> tuple[list[str], list[str] | None]:
    if agent == "claude-code":
        remove_cmd = ["claude", "mcp", "remove", "--scope", "user", "forge"]
        add_cmd = ["claude", "mcp", "add", "--scope", "user", "forge", "--", forge_bin or "forge", "mcp"]
        return remove_cmd, add_cmd
    if agent == "codex":
        remove_cmd = ["codex", "mcp", "remove", "forge"]
        add_cmd = ["codex", "mcp", "add", "forge", "--", forge_bin or "forge", "mcp"]
        return remove_cmd, add_cmd
    raise ValueError(f"No CLI MCP strategy for agent '{agent}'.")


def _manual_hint(agent: str, forge_bin: str) -> str:
    if agent == "claude-code":
        return f'claude mcp add --scope user forge -- "{forge_bin}" mcp'
    if agent == "codex":
        return f'codex mcp add forge -- "{forge_bin}" mcp'
    return f"{forge_bin} setup --agent {agent}"


def configure_agent_mcp(agent: str, forge_bin: str, *, home: Path | None = None) -> dict[str, Any]:
    """Register FORGE stdio MCP server with an external coding agent."""
    user_home = home or Path.home()
    if agent in _CLI_AGENT_CMDS:
        cli = _CLI_AGENT_CMDS[agent]
        if shutil.which(cli) is None:
            return {
                "status": "skipped_cli_missing",
                "hint": _manual_hint(agent, forge_bin),
            }
        remove_cmd, add_cmd = _cli_mcp_commands(agent, forge_bin)
        subprocess.run(remove_cmd, capture_output=True, text=True, check=False)
        assert add_cmd is not None
        proc = subprocess.run(add_cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return {"status": "configured", "command": [forge_bin, "mcp"]}
        detail = (proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}")[-300:]
        return {"status": "error", "detail": detail}

    if agent in _JSON_AGENT_SPECS:
        rel_parts, section_key, schema_url = _JSON_AGENT_SPECS[agent]
        cfg_path = user_home.joinpath(*rel_parts)

        def _mutate(data: dict[str, Any]) -> str:
            if schema_url and "$schema" not in data:
                data["$schema"] = schema_url
            section = data.get(section_key)
            if section is None:
                section = {}
                data[section_key] = section
            elif not isinstance(section, dict):
                return "manual_required"
            if agent == "opencode":
                section["forge"] = {"type": "local", "command": [forge_bin, "mcp"], "enabled": True}
            else:
                section["forge"] = {"command": forge_bin, "args": ["mcp"]}
            return "configured"

        result = _update_json_config(cfg_path, _mutate, create_if_missing=True)
        if result["status"] == "manual_required" and "detail" not in result:
            result["detail"] = f"Existing '{section_key}' field is not a JSON object; left untouched."
        return result

    raise ValueError(f"Unsupported agent '{agent}'.")


def remove_agent_mcp(agent: str, *, home: Path | None = None) -> dict[str, Any]:
    """Unregister FORGE stdio MCP server from an external coding agent."""
    user_home = home or Path.home()
    if agent in _CLI_AGENT_CMDS:
        cli = _CLI_AGENT_CMDS[agent]
        if shutil.which(cli) is None:
            return {"status": "skipped_cli_missing"}
        remove_cmd, _ = _cli_mcp_commands(agent)
        proc = subprocess.run(remove_cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return {"status": "removed"}
        combined = f"{proc.stdout}\n{proc.stderr}".strip()
        lower = combined.lower()
        if any(marker in lower for marker in _CLI_ABSENT_MARKERS):
            return {"status": "not_configured"}
        return {"status": "error", "detail": (combined or f"exit code {proc.returncode}")[-300:]}

    if agent in _JSON_AGENT_SPECS:
        rel_parts, section_key, _ = _JSON_AGENT_SPECS[agent]
        cfg_path = user_home.joinpath(*rel_parts)

        def _mutate(data: dict[str, Any]) -> str:
            section = data.get(section_key)
            if section is None:
                return "not_configured"
            if not isinstance(section, dict):
                return "manual_required"
            if "forge" not in section:
                return "not_configured"
            del section["forge"]
            return "removed"

        result = _update_json_config(cfg_path, _mutate, create_if_missing=False)
        if result["status"] == "manual_required" and "detail" not in result:
            result["detail"] = f"Existing '{section_key}' field is not a JSON object; left untouched."
        return result

    raise ValueError(f"Unsupported agent '{agent}'.")


def setup_agents(
    agents: Sequence[str] | None = None,
    *,
    forge_bin: str | None = None,
    install_mcp: bool = True,
    install_skills: bool = True,
    home: Path | None = None,
) -> dict[str, Any]:
    """Auto-detect or target coding agents and configure FORGE MCP + SKILL.md."""
    user_home = home or Path.home()
    resolved_bin = resolve_forge_binary(forge_bin)
    targets = _normalize_agents(agents, default_detect=True, home=user_home)

    results: dict[str, dict[str, Any]] = {}
    for agent in targets:
        entry: dict[str, Any] = {}
        if install_mcp:
            entry["mcp"] = configure_agent_mcp(agent, resolved_bin, home=user_home)
        else:
            entry["mcp"] = {"status": "skipped"}
        if install_skills:
            try:
                installed_path = install_skill(agent, home=user_home)
                entry["skill"] = {"status": "installed", "path": str(installed_path)}
            except Exception as exc:
                entry["skill"] = {"status": "error", "detail": str(exc)}
        else:
            entry["skill"] = {"status": "skipped"}
        results[agent] = entry

    return {
        "forge_bin": resolved_bin,
        "detected_agents": targets if not agents else detect_installed_agents(user_home),
        "target_agents": targets,
        "agents": results,
    }


def _find_forge_data_files(home_dir: Path) -> list[Path]:
    return [home_dir / name for name in _FORGE_DATA_FILES if (home_dir / name).is_file()]


def _inspect_docker_image_exists(tag: str) -> str:
    if shutil.which("docker") is None:
        return "docker_missing"
    proc = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, text=True, check=False)
    return "present" if proc.returncode == 0 else "not_present"


def plan_uninstall(
    *,
    agents: Sequence[str] | None = None,
    forge_home: Path | None = None,
    purge_data: bool = False,
    remove_runners: bool = False,
    agents_only: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Inspect without mutating what `forge uninstall` would remove."""
    user_home = home or Path.home()
    resolved_forge_home = (forge_home or get_forge_home()).expanduser().resolve()
    targets = _normalize_agents(agents, default_detect=False, home=user_home)

    agent_plan: dict[str, dict[str, Any]] = {}
    for agent in targets:
        skill_path = user_home.joinpath(*SKILL_AGENT_PATHS[agent])
        skill_state = "would_remove" if skill_path.is_file() else "not_installed"
        if agent in _CLI_AGENT_CMDS:
            cli_present = shutil.which(_CLI_AGENT_CMDS[agent]) is not None
            mcp_info: dict[str, Any] = {
                "status": "would_remove_if_configured" if cli_present else "skipped_cli_missing"
            }
        else:
            rel_parts, section_key, _ = _JSON_AGENT_SPECS[agent]
            cfg_path = user_home.joinpath(*rel_parts)
            entry_state = _inspect_json_entry(cfg_path, section_key)
            mapped = {
                "configured": "would_remove",
                "not_configured": "not_configured",
                "manual_required": "manual_required",
            }[entry_state]
            mcp_info = {"status": mapped, "path": str(cfg_path)}
        agent_plan[agent] = {
            "mcp": mcp_info,
            "skill": {"status": skill_state, "path": str(skill_path)},
        }

    existing_data = [str(p) for p in _find_forge_data_files(resolved_forge_home)]
    if purge_data:
        data_plan: dict[str, Any] = {
            "action": "purge" if existing_data else "nothing_to_purge",
            "forge_home": str(resolved_forge_home),
            "files": existing_data,
        }
    else:
        data_plan = {
            "action": "preserve",
            "forge_home": str(resolved_forge_home),
            "files": existing_data,
        }

    if remove_runners:
        runners_plan: dict[str, Any] = {
            "action": "remove",
            "images": {tag: _inspect_docker_image_exists(tag) for tag in _RUNNER_IMAGES},
            "note": "Shared postgres:16 image is left untouched.",
        }
    else:
        runners_plan = {"action": "preserve", "images": {}}

    return {
        "dry_run": True,
        "agents_only": agents_only,
        "agents": agent_plan,
        "data": data_plan,
        "runners": runners_plan,
    }


def run_uninstall(
    *,
    agents: Sequence[str] | None = None,
    forge_home: Path | None = None,
    purge_data: bool = False,
    remove_runners: bool = False,
    agents_only: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Disconnect FORGE from coding agents and optionally purge data/runners."""
    user_home = home or Path.home()
    resolved_forge_home = (forge_home or get_forge_home()).expanduser().resolve()
    targets = _normalize_agents(agents, default_detect=False, home=user_home)

    agent_results: dict[str, dict[str, Any]] = {}
    for agent in targets:
        agent_results[agent] = {
            "mcp": remove_agent_mcp(agent, home=user_home),
            "skill": uninstall_skill(agent, home=user_home),
        }

    removed_data: list[str] = []
    if purge_data:
        for path in _find_forge_data_files(resolved_forge_home):
            path.unlink()
            removed_data.append(str(path))
        dir_removed = False
        if resolved_forge_home.is_dir():
            try:
                resolved_forge_home.rmdir()
                dir_removed = True
            except OSError:
                dir_removed = False
        data_result: dict[str, Any] = {
            "action": "purged" if removed_data else "nothing_to_purge",
            "forge_home": str(resolved_forge_home),
            "removed_files": removed_data,
            "removed_dir": dir_removed,
        }
    else:
        existing_data = [str(p) for p in _find_forge_data_files(resolved_forge_home)]
        data_result = {
            "action": "preserved",
            "forge_home": str(resolved_forge_home),
            "preserved_files": existing_data,
        }

    runner_results: dict[str, Any] = {}
    if remove_runners:
        if shutil.which("docker") is None:
            runner_results = {"action": "skipped_docker_missing", "images": {}}
        else:
            per_image: dict[str, str] = {}
            for tag in _RUNNER_IMAGES:
                insp = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, text=True, check=False)
                if insp.returncode != 0:
                    per_image[tag] = "not_present"
                    continue
                rm_proc = subprocess.run(["docker", "image", "rm", "-f", tag], capture_output=True, text=True, check=False)
                per_image[tag] = "removed" if rm_proc.returncode == 0 else f"error: {rm_proc.stderr.strip()}"
            runner_results = {
                "action": "removed",
                "images": per_image,
                "note": "Shared postgres:16 image was left untouched.",
            }
    else:
        runner_results = {"action": "preserved", "images": {}}

    return {
        "dry_run": False,
        "agents_only": agents_only,
        "agents": agent_results,
        "data": data_result,
        "runners": runner_results,
    }
