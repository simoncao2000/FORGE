#!/usr/bin/env python3
"""Build pinned FORGE runner container images and record their digests."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

IMAGES = (
    ("forge-runner-polyglot:v1", Path("docker/Dockerfile.polyglot")),
    ("forge-runner-rust:v1", Path("docker/Dockerfile.rust")),
)


def _inspect_image(tag: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["docker", "image", "inspect", tag, "--format", "{{json .}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to inspect built image {tag}: {proc.stderr.strip() or proc.stdout.strip()}")
    data = json.loads(proc.stdout)
    repo_digests = data.get("RepoDigests") or []
    image_id = str(data.get("Id", ""))
    return {
        "tag": tag,
        "id": image_id,
        "repo_digests": repo_digests,
        "digest": repo_digests[0] if repo_digests else image_id,
        "architecture": data.get("Architecture", ""),
        "os": data.get("Os", ""),
        "created": data.get("Created", ""),
    }


def build_runners(repo_root: Path, *, manifest_path: Path | None = None, no_cache: bool = False) -> dict[str, Any]:
    if shutil.which("docker") is None:
        raise RuntimeError("Docker CLI not found on PATH.")
    info_proc = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True)
    if info_proc.returncode != 0:
        raise RuntimeError(f"Docker daemon is unreachable: {info_proc.stderr.strip() or info_proc.stdout.strip()}")

    records: dict[str, Any] = {}
    for tag, rel_dockerfile in IMAGES:
        dockerfile = repo_root / rel_dockerfile
        if not dockerfile.is_file():
            raise FileNotFoundError(f"Missing Dockerfile: {dockerfile}")
        cmd = ["docker", "build", "-f", str(dockerfile), "-t", tag]
        if no_cache:
            cmd.append("--no-cache")
        cmd.append(str(repo_root))
        print(f"[setup_runners] Building {tag} from {rel_dockerfile}...", flush=True)
        build_proc = subprocess.run(cmd, cwd=repo_root, check=False)
        if build_proc.returncode != 0:
            raise RuntimeError(f"docker build failed for {tag} (exit code {build_proc.returncode}).")
        records[tag] = _inspect_image(tag)

    pg_proc = subprocess.run(
        ["docker", "image", "inspect", "postgres:16", "--format", "{{json .}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if pg_proc.returncode == 0:
        records["postgres:16"] = _inspect_image("postgres:16")

    manifest = {
        "built_at": datetime.now(UTC).isoformat(),
        "docker_version": info_proc.stdout.strip(),
        "images": records,
    }
    print(json.dumps(manifest, indent=2), flush=True)

    if manifest_path is not None:
        target = manifest_path.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build FORGE isolated runner Docker images.")
    parser.add_argument("--manifest", type=Path, default=None, help="Optional JSON path to record image digests.")
    parser.add_argument("--no-cache", action="store_true", help="Pass --no-cache to docker build.")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    try:
        build_runners(repo_root, manifest_path=args.manifest, no_cache=args.no_cache)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
