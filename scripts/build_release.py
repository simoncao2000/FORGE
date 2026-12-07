#!/usr/bin/env python3
"""Build a self-contained FORGE release wheel (plus optional sdist) and SHA-256 manifest."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REQUIRED_WHEEL_ENTRIES: tuple[str, ...] = (
    "forge_core/storage/migrations/001_initial.sql",
    "forge_core/storage/migrations/008_downgraded_legacy_marker.sql",
    "forge_core/web_dist/index.html",
    "forge_core/bundled/SKILL.md",
    "forge_core/bundled/docker/Dockerfile.polyglot",
    "forge_core/bundled/docker/Dockerfile.rust",
    "forge_core/bundled/fixtures/sample.pdf",
    "forge_core/bundled/fixtures/ml_synthetic_events.csv",
)


def _stage_assets(repo_root: Path) -> tuple[Path, Path]:
    pkg_root = repo_root / "services" / "core" / "forge_core"
    web_dist_src = repo_root / "apps" / "web" / "dist"
    if not (web_dist_src / "index.html").is_file():
        raise FileNotFoundError(f"Built dashboard missing at {web_dist_src / 'index.html'}.")

    web_dist_dst = pkg_root / "web_dist"
    bundled_dst = pkg_root / "bundled"
    shutil.rmtree(web_dist_dst, ignore_errors=True)
    shutil.rmtree(bundled_dst, ignore_errors=True)

    shutil.copytree(web_dist_src, web_dist_dst)

    bundled_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo_root / "skills" / "forge" / "SKILL.md", bundled_dst / "SKILL.md")

    docker_dst = bundled_dst / "docker"
    docker_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo_root / "docker" / "Dockerfile.polyglot", docker_dst / "Dockerfile.polyglot")
    shutil.copy2(repo_root / "docker" / "Dockerfile.rust", docker_dst / "Dockerfile.rust")

    fixtures_dst = bundled_dst / "fixtures"
    fixtures_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo_root / "content" / "fixtures" / "sample.pdf", fixtures_dst / "sample.pdf")
    shutil.copy2(
        repo_root / "content" / "fixtures" / "ml_synthetic_events.csv",
        fixtures_dst / "ml_synthetic_events.csv",
    )
    return web_dist_dst, bundled_dst


def _verify_wheel(wheel_path: Path) -> None:
    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
    missing = [entry for entry in REQUIRED_WHEEL_ENTRIES if entry not in names]
    if missing:
        raise RuntimeError(f"Built wheel {wheel_path.name} is missing required bundled files: {missing}")


def _write_checksums(out_dir: Path) -> Path:
    files = sorted(
        p for p in out_dir.iterdir() if p.is_file() and p.name != "SHA256SUMS.txt"
    )
    lines: list[str] = []
    for path in files:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sums_path


def build_release(
    repo_root: Path,
    *,
    out_dir: Path,
    skip_web_build: bool = False,
    build_sdist: bool = False,
) -> Path:
    if not skip_web_build:
        pnpm_exe = shutil.which("pnpm")
        if pnpm_exe is None:
            raise RuntimeError("pnpm executable not found on PATH.")
        print("[build_release] Building apps/web production bundle...", flush=True)
        subprocess.run([pnpm_exe, "-C", str(repo_root / "apps" / "web"), "build"], check=True)

    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    web_dist_dst, bundled_dst = _stage_assets(repo_root)
    try:
        has_build_mod = importlib.util.find_spec("build") is not None
        if has_build_mod:
            print("[build_release] Building wheel via python -m build...", flush=True)
            subprocess.run(
                [sys.executable, "-m", "build", "--wheel", "--outdir", str(out_dir), str(repo_root)],
                check=True,
            )
            if build_sdist:
                print("[build_release] Building source archive (sdist)...", flush=True)
                subprocess.run(
                    [sys.executable, "-m", "build", "--sdist", "--outdir", str(out_dir), str(repo_root)],
                    check=True,
                )
        else:
            if build_sdist:
                raise RuntimeError("Building sdist requires the 'build' package (`pip install build`).")
            print("[build_release] Building wheel via pip wheel --no-deps...", flush=True)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "wheel",
                    "--no-deps",
                    "--wheel-dir",
                    str(out_dir),
                    str(repo_root),
                ],
                check=True,
            )
    finally:
        shutil.rmtree(web_dist_dst, ignore_errors=True)
        shutil.rmtree(bundled_dst, ignore_errors=True)

    wheels = sorted(out_dir.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected exactly 1 built wheel in {out_dir}, found {[w.name for w in wheels]}")
    _verify_wheel(wheels[0])
    sums_path = _write_checksums(out_dir)
    print(f"[build_release] Built {wheels[0].name} and {sums_path.name}", flush=True)
    return wheels[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build FORGE self-contained release artifacts.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (default: dist/).")
    parser.add_argument("--skip-web-build", action="store_true", help="Reuse existing apps/web/dist/ build.")
    parser.add_argument("--sdist", action="store_true", help="Also build source tarball via python -m build.")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    out_dir = (args.out_dir or (repo_root / "dist")).expanduser().resolve()
    try:
        build_release(
            repo_root,
            out_dir=out_dir,
            skip_web_build=args.skip_web_build,
            build_sdist=args.sdist,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
