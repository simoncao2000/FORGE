"""Unit tests for self-contained wheel asset resolution and user setup CLI commands."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forge_core import __version__, config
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
