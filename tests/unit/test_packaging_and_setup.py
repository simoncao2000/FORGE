"""Unit tests for self-contained wheel asset resolution and user setup CLI commands."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from forge_core import __version__, agent_setup, config
from forge_core.api.app import create_app
from forge_core.cli.main import main as cli_main
from forge_core.services import ForgeService


def test_cli_version_matches_package(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"forge {__version__}"


def test_cli_skill_stdout_out_and_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_main(["skill"]) == 0
    stdout = capsys.readouterr().out
    assert "# FORGE tutor" in stdout

    custom_dest = tmp_path / "exported" / "SKILL.md"
    assert cli_main(["skill", "--out", str(custom_dest)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["installed"]) == custom_dest.resolve()
    assert custom_dest.read_text(encoding="utf-8") == stdout

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert cli_main(["skill", "--install", "claude-code"]) == 0
    installed = json.loads(capsys.readouterr().out)
    target = fake_home / ".claude" / "skills" / "forge" / "SKILL.md"
    assert installed == {"installed": str(target), "agent": "claude-code"}
    assert "# FORGE tutor" in target.read_text(encoding="utf-8")


def test_packaged_asset_fallbacks_when_repo_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_cwd = tmp_path / "outside-repo"
    empty_cwd.mkdir()

    fake_pkg = tmp_path / "site-packages" / "forge_core"
    (fake_pkg / "web_dist" / "assets").mkdir(parents=True)
    (fake_pkg / "web_dist" / "index.html").write_text(
        "<!doctype html><html><body>Packaged FORGE UI</body></html>", encoding="utf-8"
    )
    (fake_pkg / "bundled" / "docker").mkdir(parents=True)
    (fake_pkg / "bundled" / "docker" / "Dockerfile.polyglot").write_text("FROM scratch\n", encoding="utf-8")
    (fake_pkg / "bundled" / "docker" / "Dockerfile.rust").write_text("FROM scratch\n", encoding="utf-8")
    (fake_pkg / "bundled" / "fixtures").mkdir(parents=True)
    (fake_pkg / "bundled" / "fixtures" / "sample.pdf").write_bytes(b"%PDF-1.4\n")
    (fake_pkg / "bundled" / "fixtures" / "ml_synthetic_events.csv").write_text("col\n", encoding="utf-8")
    (fake_pkg / "bundled" / "SKILL.md").write_text("# FORGE tutor\n", encoding="utf-8")

    monkeypatch.setattr(config, "resolve_repo_root", lambda: empty_cwd)
    monkeypatch.setattr(config, "package_root", lambda: fake_pkg)

    assert config.resolve_web_dist_dir() == (fake_pkg / "web_dist").resolve()
    assert config.resolve_fixtures_dir() == (fake_pkg / "bundled" / "fixtures").resolve()
    assert config.resolve_skill_path() == (fake_pkg / "bundled" / "SKILL.md").resolve()
    assert config.resolve_docker_dir() == (fake_pkg / "bundled" / "docker").resolve()

    svc = ForgeService(forge_home=tmp_path / "forge-home", repo_root=empty_cwd)
    client = TestClient(create_app(svc))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Packaged FORGE UI" in resp.text
    health = client.get("/api/v1/health").json()
    assert health["version"] == __version__


def test_build_release_stages_and_cleans_up_without_leaving_artifacts(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    fake_repo = tmp_path / "repo"
    (fake_repo / "apps" / "web" / "dist" / "assets").mkdir(parents=True)
    (fake_repo / "apps" / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    (fake_repo / "apps" / "web" / "dist" / "assets" / "app.js").write_text("console.log(1);", encoding="utf-8")
    (fake_repo / "skills" / "forge").mkdir(parents=True)
    shutil.copy2(repo_root / "skills" / "forge" / "SKILL.md", fake_repo / "skills" / "forge" / "SKILL.md")
    (fake_repo / "docker").mkdir()
    shutil.copy2(repo_root / "docker" / "Dockerfile.polyglot", fake_repo / "docker" / "Dockerfile.polyglot")
    shutil.copy2(repo_root / "docker" / "Dockerfile.rust", fake_repo / "docker" / "Dockerfile.rust")
    (fake_repo / "content" / "fixtures").mkdir(parents=True)
    shutil.copy2(repo_root / "content" / "fixtures" / "sample.pdf", fake_repo / "content" / "fixtures" / "sample.pdf")
    shutil.copy2(
        repo_root / "content" / "fixtures" / "ml_synthetic_events.csv",
        fake_repo / "content" / "fixtures" / "ml_synthetic_events.csv",
    )
    pkg = fake_repo / "services" / "core" / "forge_core"
    pkg.mkdir(parents=True)

    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location("build_release", repo_root / "scripts" / "build_release.py")
    assert spec is not None and spec.loader is not None
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)

    web_dst, bundled_dst = mod._stage_assets(fake_repo)
    try:
        assert (web_dst / "index.html").is_file()
        assert (web_dst / "assets" / "app.js").is_file()
        assert (bundled_dst / "SKILL.md").is_file()
        assert (bundled_dst / "docker" / "Dockerfile.polyglot").is_file()
        assert (bundled_dst / "docker" / "Dockerfile.rust").is_file()
        assert (bundled_dst / "fixtures" / "sample.pdf").is_file()
        assert (bundled_dst / "fixtures" / "ml_synthetic_events.csv").is_file()
    finally:
        shutil.rmtree(web_dst, ignore_errors=True)
        shutil.rmtree(bundled_dst, ignore_errors=True)

    assert not (pkg / "web_dist").exists()
    assert not (pkg / "bundled").exists()


def test_detect_installed_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(agent_setup.shutil, "which", lambda cmd: "/usr/local/bin/codex" if cmd == "codex" else None)

    detected = agent_setup.detect_installed_agents()
    assert detected == ["claude-code", "codex", "antigravity"]


def test_setup_and_uninstall_json_agents_preserve_existing_config_and_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    opencode_dir = fake_home / ".config" / "opencode"
    opencode_dir.mkdir(parents=True)
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)

    opencode_cfg = opencode_dir / "opencode.json"
    opencode_cfg.write_text(
        json.dumps({"mcp": {"other": {"type": "local", "command": ["other-tool"]}}, "theme": "dark"}),
        encoding="utf-8",
    )
    os.chmod(opencode_cfg, 0o600)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(agent_setup.shutil, "which", lambda _cmd: None)
    monkeypatch.setenv("FORGE_HOME", str(tmp_path / "forge-home"))

    # First setup run configures detected JSON agents cleanly.
    assert cli_main(["setup", "--forge-bin", "/tmp/bin/forge", "--json"]) == 0
    setup_out = json.loads(capsys.readouterr().out)
    assert set(setup_out["target_agents"]) == {"opencode", "antigravity"}

    # Re-running setup is idempotent.
    assert cli_main(["setup", "--forge-bin", "/tmp/bin/forge", "--json"]) == 0
    capsys.readouterr()

    oc_data = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    assert oc_data["theme"] == "dark"
    assert oc_data["mcp"]["other"] == {"type": "local", "command": ["other-tool"]}
    assert oc_data["mcp"]["forge"] == {"type": "local", "command": ["/tmp/bin/forge", "mcp"], "enabled": True}
    assert stat.S_IMODE(opencode_cfg.stat().st_mode) == 0o600

    ag_cfg = fake_home / ".gemini" / "antigravity" / "mcp_config.json"
    ag_data = json.loads(ag_cfg.read_text(encoding="utf-8"))
    assert ag_data["mcpServers"]["forge"] == {"command": "/tmp/bin/forge", "args": ["mcp"]}
    assert (opencode_dir / "skills" / "forge" / "SKILL.md").is_file()
    assert (fake_home / ".gemini" / "antigravity" / "skills" / "forge" / "SKILL.md").is_file()

    # Dry-run uninstall makes zero modifications.
    assert cli_main(["uninstall", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True
    assert dry["agents"]["opencode"]["mcp"]["status"] == "would_remove"
    assert dry["agents"]["opencode"]["skill"]["status"] == "would_remove"
    assert "forge" in json.loads(opencode_cfg.read_text(encoding="utf-8"))["mcp"]

    # Applied --agents-only removes forge entries + skills while keeping other configs intact.
    assert cli_main(["uninstall", "--yes", "--agents-only", "--json"]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["dry_run"] is False
    assert applied["agents"]["opencode"]["mcp"]["status"] == "removed"
    assert applied["agents"]["opencode"]["skill"]["status"] == "removed"
    assert applied["agents"]["antigravity"]["mcp"]["status"] == "removed"
    assert applied["agents"]["antigravity"]["skill"]["status"] == "removed"

    oc_after = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    assert "forge" not in oc_after["mcp"]
    assert oc_after["mcp"]["other"] == {"type": "local", "command": ["other-tool"]}
    assert stat.S_IMODE(opencode_cfg.stat().st_mode) == 0o600
    assert not (opencode_dir / "skills" / "forge").exists()
    assert not (fake_home / ".gemini" / "antigravity" / "skills" / "forge").exists()


def test_setup_and_uninstall_malformed_json_leaves_file_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    opencode_dir = fake_home / ".config" / "opencode"
    opencode_dir.mkdir(parents=True)
    raw_bad = "{ not valid json // comment\n"
    opencode_cfg = opencode_dir / "opencode.json"
    opencode_cfg.write_text(raw_bad, encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(agent_setup.shutil, "which", lambda _cmd: None)

    assert cli_main(["setup", "--agent", "opencode", "--forge-bin", "/tmp/bin/forge", "--json"]) == 0
    res_setup = json.loads(capsys.readouterr().out)
    assert res_setup["agents"]["opencode"]["mcp"]["status"] == "manual_required"
    assert opencode_cfg.read_text(encoding="utf-8") == raw_bad

    assert cli_main(["uninstall", "--agent", "opencode", "--yes", "--agents-only", "--json"]) == 0
    res_un = json.loads(capsys.readouterr().out)
    assert res_un["agents"]["opencode"]["mcp"]["status"] == "manual_required"
    assert opencode_cfg.read_text(encoding="utf-8") == raw_bad


def test_setup_and_uninstall_cli_agents_claude_and_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(
        agent_setup.shutil,
        "which",
        lambda cmd: f"/usr/local/bin/{cmd}" if cmd in {"claude", "codex"} else None,
    )

    calls: list[list[str]] = []
    first_claude_remove = True
    second_uninstall = False

    def fake_run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        nonlocal first_claude_remove
        calls.append(cmd)
        if cmd[:3] == ["claude", "mcp", "remove"]:
            if first_claude_remove:
                first_claude_remove = False
                return SimpleNamespace(returncode=1, stdout="", stderr="No MCP server found with name: forge")
            if second_uninstall:
                return SimpleNamespace(returncode=1, stdout="", stderr="No MCP server found with name: forge")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(agent_setup.subprocess, "run", fake_run)

    assert cli_main(["setup", "--forge-bin", "/opt/forge/bin/forge", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["agents"]["claude-code"]["mcp"]["status"] == "configured"
    assert out["agents"]["codex"]["mcp"]["status"] == "configured"
    assert (fake_home / ".claude" / "skills" / "forge" / "SKILL.md").is_file()
    assert (fake_home / ".codex" / "skills" / "forge" / "SKILL.md").is_file()
    assert calls[:4] == [
        ["claude", "mcp", "remove", "--scope", "user", "forge"],
        ["claude", "mcp", "add", "--scope", "user", "forge", "--", "/opt/forge/bin/forge", "mcp"],
        ["codex", "mcp", "remove", "forge"],
        ["codex", "mcp", "add", "forge", "--", "/opt/forge/bin/forge", "mcp"],
    ]

    calls.clear()
    assert cli_main(["uninstall", "--agent", "claude-code", "--agent", "codex", "--yes", "--json"]) == 0
    un = json.loads(capsys.readouterr().out)
    assert un["agents"]["claude-code"]["mcp"]["status"] == "removed"
    assert un["agents"]["codex"]["mcp"]["status"] == "removed"
    assert calls == [
        ["claude", "mcp", "remove", "--scope", "user", "forge"],
        ["codex", "mcp", "remove", "forge"],
    ]
    assert not (fake_home / ".claude" / "skills" / "forge").exists()
    assert not (fake_home / ".codex" / "skills" / "forge").exists()

    second_uninstall = True
    assert cli_main(["uninstall", "--agent", "claude-code", "--yes", "--json"]) == 0
    un_again = json.loads(capsys.readouterr().out)
    assert un_again["agents"]["claude-code"]["mcp"]["status"] == "not_configured"


def test_uninstall_keeps_data_by_default_and_purges_with_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    forge_home = tmp_path / "forge-data"
    ForgeService(forge_home=forge_home).init_workspace()
    extra_user_file = forge_home / "notes.txt"
    extra_user_file.write_text("keep unrelated file\n", encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(agent_setup.shutil, "which", lambda _cmd: None)

    assert cli_main(["--home", str(forge_home), "uninstall", "--yes", "--json"]) == 0
    kept = json.loads(capsys.readouterr().out)
    assert kept["data"]["action"] == "preserved"
    assert (forge_home / "forge.db").is_file()
    assert (forge_home / "config.yaml").is_file()

    assert cli_main(["--home", str(forge_home), "uninstall", "--yes", "--purge-data", "--json"]) == 0
    purged = json.loads(capsys.readouterr().out)
    assert purged["data"]["action"] == "purged"
    assert purged["data"]["removed_dir"] is False
    assert not (forge_home / "forge.db").exists()
    assert not (forge_home / "config.yaml").exists()
    assert extra_user_file.is_file()


def test_skill_uninstall_removes_skill_and_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    assert cli_main(["skill", "--install", "claude-code"]) == 0
    capsys.readouterr()
    skill_dir = fake_home / ".claude" / "skills" / "forge"
    assert (skill_dir / "SKILL.md").is_file()

    assert cli_main(["skill", "--uninstall", "claude-code"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res == {"uninstalled": str(skill_dir / "SKILL.md"), "agent": "claude-code", "status": "removed"}
    assert not skill_dir.exists()

    assert cli_main(["skill", "--uninstall", "claude-code"]) == 0
    res_again = json.loads(capsys.readouterr().out)
    assert res_again["status"] == "not_installed"


def test_versions_stay_in_sync() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    root_pkg = json.loads((repo_root / "package.json").read_text(encoding="utf-8"))
    web_pkg = json.loads((repo_root / "apps" / "web" / "package.json").read_text(encoding="utf-8"))

    assert pyproject["project"]["version"] == __version__
    assert root_pkg["version"] == __version__
    assert web_pkg["version"] == __version__


def test_npx_launcher_cli_version_and_help() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node executable not available on PATH")
    repo_root = Path(__file__).resolve().parents[2]
    launcher = repo_root / "bin" / "forge-mentor.mjs"

    ver = subprocess.run([node, str(launcher), "--version"], capture_output=True, text=True, check=False)
    assert ver.returncode == 0
    assert ver.stdout.strip() == f"forge-mentor {__version__}"

    hlp = subprocess.run([node, str(launcher), "--help"], capture_output=True, text=True, check=False)
    assert hlp.returncode == 0
    assert "npx -y github:simoncao2000/FORGE" in hlp.stdout
    assert "uninstall" in hlp.stdout

    bad = subprocess.run([node, str(launcher), "--purge-data"], capture_output=True, text=True, check=False)
    assert bad.returncode == 2
