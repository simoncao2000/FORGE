#!/usr/bin/env python3
"""Measure FORGE v1 acceptance performance budgets (SPEC Section 12 A31)."""

from __future__ import annotations

import json
import os
import platform
import resource
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_PATH = REPO_ROOT / "services" / "core"
if str(CORE_PATH) not in sys.path:
    sys.path.insert(0, str(CORE_PATH))

from forge_core.config import ForgeConfig  # noqa: E402
from forge_core.domain.models import ExerciseKind, ExerciseVersion, Review, ReviewState, Skill, VerificationKind  # noqa: E402
from forge_core.learning.scheduler import Scheduler  # noqa: E402
from forge_core.services import ForgeService  # noqa: E402


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _process_rss_mib(pid: int) -> float | None:
    if sys.platform in ("darwin", "linux"):
        proc = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            rss_kib = int(proc.stdout.strip().splitlines()[-1])
            return round(rss_kib / 1024.0, 2)
    return None


def _self_max_rss_mib() -> float:
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
    return round(raw / divisor, 2)


def measure_cold_start_and_server_rss() -> dict[str, Any]:
    """Boot a real ForgeService + uvicorn loopback server against a fresh FORGE_HOME and measure time & RSS."""
    with tempfile.TemporaryDirectory(prefix="forge-perf-") as tmpdir:
        port = _free_loopback_port()
        env = dict(os.environ)
        env["FORGE_HOME"] = tmpdir
        env["FORGE_REPO_ROOT"] = str(REPO_ROOT)
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{CORE_PATH}{os.pathsep}{existing_pp}" if existing_pp else str(CORE_PATH)

        cmd = [
            sys.executable,
            "-m",
            "forge_core.cli.main",
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            url = f"http://127.0.0.1:{port}/api/v1/health"
            deadline = t0 + 15.0
            ready_payload: dict[str, Any] | None = None
            with httpx.Client(timeout=1.0, trust_env=False) as client:
                while time.perf_counter() < deadline:
                    if proc.poll() is not None:
                        stderr = proc.stderr.read() if proc.stderr else ""
                        raise RuntimeError(f"Server exited early ({proc.returncode}): {stderr}")
                    try:
                        resp = client.get(url)
                        if resp.status_code == 200:
                            ready_payload = resp.json()
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.05)

            cold_start_s = round(time.perf_counter() - t0, 4)
            if ready_payload is None:
                raise RuntimeError("Timed out waiting for cold-start FORGE server /api/v1/health")
            rss_mib = _process_rss_mib(proc.pid)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    with tempfile.TemporaryDirectory(prefix="forge-perf-svc-") as tmp_svc:
        s0 = time.perf_counter()
        svc = ForgeService(forge_home=tmp_svc, repo_root=REPO_ROOT)
        svc.init_workspace()
        service_init_s = round(time.perf_counter() - s0, 4)

    return {
        "cold_start_seconds": cold_start_s,
        "service_init_seconds": service_init_s,
        "idle_server_rss_mib": rss_mib if rss_mib is not None else _self_max_rss_mib(),
    }


def measure_scheduler_1000_skills() -> float:
    """Measure Scheduler.plan() latency across 1,000 synthetic skills and exercises."""
    cfg = ForgeConfig()
    scheduler = Scheduler(cfg)
    now_utc = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)

    skills: dict[str, Skill] = {}
    exercises: dict[str, ExerciseVersion] = {}
    reviews: dict[str, Review] = {}
    for idx in range(1000):
        sid = f"perf.skill.{idx:04d}"
        skills[sid] = Skill(
            skill_id=sid,
            pack_id="perf",
            title=f"Skill {idx}",
            description="Synthetic performance test skill",
            track="perf",
            current_version=1,
            is_practical=True,
        )
        ex_id = f"ex-{idx:04d}"
        exercises[f"{ex_id}@1"] = ExerciseVersion(
            exercise_version_id=f"{ex_id}@1",
            exercise_id=ex_id,
            skill_id=sid,
            skill_version=1,
            version=1,
            kind=ExerciseKind.RECALL if idx % 3 == 0 else ExerciseKind.IMPLEMENTATION,
            difficulty=2,
            expected_minutes=10,
            runner="manual",
            verification_kind=VerificationKind.RUBRIC_ONLY,
            prompt="Prompt",
            fixture_hash="f",
            test_hash="t",
            rubric_hash="r",
            is_recall=(idx % 3 == 0),
        )
        if idx % 5 == 0:
            reviews[sid] = Review(
                review_id=f"rev-{idx}",
                learner_id="perf-learner",
                skill_id=sid,
                due_local_date="2026-06-10",
                due_utc="2026-06-10T05:00:00+00:00",
                timezone="America/Chicago",
                interval_index=1,
                state=ReviewState.DUE,
                updated_at="2026-06-09T00:00:00+00:00",
            )

    t0 = time.perf_counter()
    plan = scheduler.plan(
        skills,
        {},
        reviews,
        exercises,
        budget_minutes=60,
        now_utc=now_utc,
    )
    elapsed_s = round(time.perf_counter() - t0, 4)
    assert plan.tasks
    return elapsed_s


def measure_all() -> dict[str, Any]:
    server_metrics = measure_cold_start_and_server_rss()
    plan_s = measure_scheduler_1000_skills()
    budgets = {
        "cold_start_max_seconds": 10.0,
        "scheduler_1000_skills_max_seconds": 1.0,
        "idle_server_max_rss_mib": 1024.0,
    }
    passed = (
        server_metrics["cold_start_seconds"] < budgets["cold_start_max_seconds"]
        and plan_s < budgets["scheduler_1000_skills_max_seconds"]
        and server_metrics["idle_server_rss_mib"] < budgets["idle_server_max_rss_mib"]
    )
    return {
        "measured_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        **server_metrics,
        "scheduler_1000_skills_seconds": plan_s,
        "budgets": budgets,
        "passed": passed,
    }


def main() -> int:
    metrics = measure_all()
    print(json.dumps(metrics, indent=2))
    return 0 if metrics["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
