"""Container isolation verification and fail-closed enforcement (SPEC Section 9, A18)."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

from pydantic import BaseModel, Field

from forge_core.config import RunnerConfig
from forge_core.errors import ExecutionUnavailableError

_DOCKER_TIMEOUT_SECONDS = 15


class IsolationStatus(BaseModel):
    """Structured availability report for isolated container execution."""

    available: bool
    runtime: str
    docker_version: str | None = None
    images_ready: dict[str, bool] = Field(default_factory=dict)
    image_digests: dict[str, str] = Field(default_factory=dict)
    reason: str = ""
    remediation: str = ""


def _inspect_image(image: str) -> tuple[bool, str | None]:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image, "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=_DOCKER_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    if proc.returncode != 0:
        return False, None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False, None
    repo_digests = data.get("RepoDigests") or []
    image_id = str(data.get("Id") or "")
    digest = str(repo_digests[0]) if repo_digests else image_id
    return bool(digest), (digest or None)


def _probe_container_isolation(probe_image: str) -> tuple[bool, str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "10001:10001",
        "--entrypoint",
        "/bin/sh",
        probe_image,
        "-c",
        "id -u && ! touch /probe_ro 2>/dev/null",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_DOCKER_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Container isolation probe failed to execute: {exc}"
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        return False, f"Container isolation capability check failed ({detail})."
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines or lines[0] != "10001":
        return False, f"Container did not enforce non-root UID 10001 (got {proc.stdout.strip()!r})."
    return True, ""


def _validate_docker_info(info: dict[str, Any]) -> str | None:
    os_type = info.get("OSType")
    if os_type and str(os_type).lower() != "linux":
        return f"Docker OSType is '{os_type}', but Linux container isolation is required."
    plugins = info.get("Plugins")
    if isinstance(plugins, dict) and isinstance(plugins.get("Network"), list):
        if "null" not in plugins["Network"]:
            return "Docker 'null' network driver (--network=none) is unavailable."
    if info.get("MemoryLimit") is False:
        return "Docker cgroup memory limits are disabled."
    if info.get("PidsLimit") is False:
        return "Docker cgroup pids limits are disabled."
    return None


def check_isolation(config: RunnerConfig) -> IsolationStatus:
    """Verify Docker availability, isolation capabilities, and pinned runner images."""
    configured_images = (config.polyglot_image, config.rust_image, config.postgres_image)
    empty_ready = {img: False for img in configured_images}

    if config.mode != "isolated":
        return IsolationStatus(
            available=False,
            runtime="manual_only",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason="Runner mode is 'manual_only'; isolated execution is disabled by configuration.",
            remediation="Set runner.mode to 'isolated' in config.yaml and ensure Docker is running.",
        )

    if config.network:
        return IsolationStatus(
            available=False,
            runtime="unavailable",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason="Runner network must remain disabled in FORGE v1.",
            remediation="Set runner.network to false in config.yaml.",
        )

    if shutil.which("docker") is None:
        return IsolationStatus(
            available=False,
            runtime="unavailable",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason="Docker CLI is not installed or not on PATH.",
            remediation="Install Docker Desktop (macOS/Windows) or Docker Engine (Linux) and run scripts/setup_runners.py.",
        )

    try:
        info_proc = subprocess.run(
            ["docker", "info", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=_DOCKER_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return IsolationStatus(
            available=False,
            runtime="unavailable",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason=f"Docker daemon check failed: {exc}",
            remediation="Start Docker Desktop / dockerd and retry.",
        )

    if info_proc.returncode != 0:
        err = info_proc.stderr.strip() or info_proc.stdout.strip() or f"exit code {info_proc.returncode}"
        return IsolationStatus(
            available=False,
            runtime="unavailable",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason=f"Docker daemon is unreachable: {err}",
            remediation="Start Docker Desktop / dockerd and verify 'docker info' succeeds.",
        )

    try:
        info = json.loads(info_proc.stdout)
    except json.JSONDecodeError as exc:
        return IsolationStatus(
            available=False,
            runtime="unavailable",
            docker_version=None,
            images_ready=empty_ready,
            image_digests={},
            reason=f"Failed to parse 'docker info' JSON output: {exc}",
            remediation="Verify Docker CLI and daemon compatibility.",
        )

    docker_version = str(info.get("ServerVersion") or "") or None
    info_error = _validate_docker_info(info)
    if info_error:
        return IsolationStatus(
            available=False,
            runtime="docker",
            docker_version=docker_version,
            images_ready=empty_ready,
            image_digests={},
            reason=info_error,
            remediation="Enable Linux container mode with cgroup memory/pids limits and null network plugin.",
        )

    images_ready: dict[str, bool] = {}
    image_digests: dict[str, str] = {}
    for image in configured_images:
        ready, digest = _inspect_image(image)
        images_ready[image] = ready
        if digest:
            image_digests[image] = digest

    probe_image = next((img for img in configured_images if images_ready.get(img)), None)
    if probe_image is not None:
        probe_ok, probe_err = _probe_container_isolation(probe_image)
        if not probe_ok:
            return IsolationStatus(
                available=False,
                runtime="docker",
                docker_version=docker_version,
                images_ready=images_ready,
                image_digests=image_digests,
                reason=probe_err,
                remediation="Ensure Docker supports --network=none, --read-only, --cap-drop=ALL, --security-opt=no-new-privileges, and --user 10001:10001.",
            )

    missing = [img for img, ok in images_ready.items() if not ok]
    if missing:
        reason = f"Docker isolation runtime is available, but pinned image(s) missing: {', '.join(missing)}."
        remediation = "Run python scripts/setup_runners.py (and docker pull postgres:16) to install pinned images."
    else:
        reason = "Isolated Docker runtime and all pinned runner images are ready."
        remediation = ""

    return IsolationStatus(
        available=True,
        runtime="docker",
        docker_version=docker_version,
        images_ready=images_ready,
        image_digests=image_digests,
        reason=reason,
        remediation=remediation,
    )


def require_isolation(config: RunnerConfig, image: str) -> IsolationStatus:
    """Fail closed with ExecutionUnavailableError when isolation or required image is absent (A18)."""
    status = check_isolation(config)
    if not status.available:
        raise ExecutionUnavailableError(
            status.reason or "Isolated container runtime is unavailable.",
            details={"status": status.model_dump(), "required_image": image},
        )

    if image not in status.images_ready:
        ready, digest = _inspect_image(image)
        status.images_ready[image] = ready
        if digest:
            status.image_digests[image] = digest

    if not status.images_ready.get(image, False):
        raise ExecutionUnavailableError(
            f"Required pinned runner image '{image}' is not available locally.",
            details={"status": status.model_dump(), "required_image": image},
        )
    return status
