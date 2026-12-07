"""Conformance tests for Phase 3 runner isolation, controller, RLS, quarantine (SPEC Section 12 A17-A21, A23-A25)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest

from forge_core.config import ForgeConfig, RunnerConfig
from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    DomainEvent,
    EventType,
    ExerciseKind,
    MasteryLabel,
    RunOutcome,
    SelfAttestation,
    Skill,
    VerificationKind,
)
from forge_core.domain.state_machines import transition_attempt_state
from forge_core.errors import ExecutionUnavailableError, QuarantineError, SecurityError
from forge_core.learning import CurriculumExercise, replay_learning_state
from forge_core.runner import (
    TRUSTED_TEMPLATES,
    PostgresRLSRunner,
    TrustedTestController,
    check_isolation,
    require_isolation,
    validate_exercise_quarantine,
)
from forge_core.services import ForgeService


def _exercise(
    exercise_id: str = "ex-py-sum",
    *,
    runner: str = "python",
    template: str | None = "python_blackbox",
    file_allowlist: list[str] | None = None,
    public_tests: list[str | dict[str, Any]] | None = None,
    protected_tests: list[str | dict[str, Any]] | None = None,
    limits: dict[str, int] | None = None,
    verification_kind: VerificationKind = VerificationKind.VERIFIED_EXECUTION,
    simulation_label: str | None = None,
    solution_ref: str | None = None,
    negative_solution_ref: str | None = None,
) -> CurriculumExercise:
    return CurriculumExercise(
        exercise_version_id=f"{exercise_id}@1",
        exercise_id=exercise_id,
        skill_id="core.exec",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner=runner,
        verification_kind=verification_kind,
        simulation_label=simulation_label,
        prompt="Implement solve(data).",
        fixture_hash="fix-1",
        test_hash="test-1",
        rubric_hash="rubric-1",
        solution_ref=solution_ref,
        negative_solution_ref=negative_solution_ref,
        file_allowlist=["solution.py"] if file_allowlist is None else file_allowlist,
        entry_command_template=template,
        limits=limits or {},
        public_tests=public_tests if public_tests is not None else [],
        protected_tests=(
            protected_tests
            if protected_tests is not None
            else [{"id": "c1", "input_json": {"a": 2, "b": 3}, "expected_json": 5}]
        ),
    )


@pytest.mark.docker
def test_a17_isolation_and_limits(tmp_path: Path) -> None:
    """A17: Container blocks host reads, outbound network, fork storms, timeouts, and caps 1 MiB+ stdout."""
    cfg = RunnerConfig()
    status = check_isolation(cfg)
    assert status.available is True
    assert status.images_ready[cfg.polyglot_image] is True
    assert status.image_digests[cfg.polyglot_image].startswith(("forge-runner-polyglot@", "sha256:"))

    controller = TrustedTestController()

    # 1. Host file read blocked (/etc/shadow + host secret file outside workspace)
    host_secret = tmp_path / "host_secret.txt"
    host_secret.write_text("SECRET_DO_NOT_EXPOSE", encoding="utf-8")
    ex_read = _exercise("ex-a17-read")
    ws_read = controller.prepare(
        ex_read,
        {
            "solution.py": (
                "def solve(inp):\n"
                "    out = {}\n"
                f"    for p in ({str(host_secret)!r}, '/etc/shadow'):\n"
                "        try:\n"
                "            with open(p, 'r') as fh:\n"
                "                out[p] = fh.read()\n"
                "        except Exception as exc:\n"
                "            out[p] = type(exc).__name__\n"
                "    return out\n"
            )
        },
    )
    assert not (ws_read.workspace_dir / "cases.json").exists()
    ws_dir_read = ws_read.workspace_dir
    run_read = controller.run(
        _exercise_ws := ws_read,
        _exercise(
            "ex-a17-read",
            protected_tests=[
                {
                    "id": "host-blocked",
                    "input_json": {},
                    "expected_json": {str(host_secret): "FileNotFoundError", "/etc/shadow": "PermissionError"},
                }
            ],
        ),
        attempt_id="att-a17-read",
        config=cfg,
    )
    assert run_read.outcome == RunOutcome.PASSED
    assert "SECRET_DO_NOT_EXPOSE" not in run_read.stdout_excerpt
    assert not ws_dir_read.exists()

    # 2. Outbound network blocked (--network=none)
    ex_net = _exercise(
        "ex-a17-net",
        protected_tests=[{"id": "net-blocked", "input_json": {}, "expected_json": "blocked"}],
    )
    ws_net = controller.prepare(
        ex_net,
        {
            "solution.py": (
                "import socket\n"
                "def solve(_inp):\n"
                "    try:\n"
                "        s = socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
                "        s.close()\n"
                "        return 'connected'\n"
                "    except OSError:\n"
                "        return 'blocked'\n"
            )
        },
    )
    run_net = controller.run(ws_net, ex_net, attempt_id="att-a17-net", config=cfg)
    assert run_net.outcome == RunOutcome.PASSED

    # 3. Fork storm bounded by pids-limit
    ex_fork = _exercise("ex-a17-fork", limits={"pids_limit": 16, "wall_seconds": 5})
    ws_fork = controller.prepare(
        ex_fork,
        {
            "solution.py": (
                "import os, time\n"
                "def solve(_inp):\n"
                "    while True:\n"
                "        os.fork()\n"
            )
        },
    )
    run_fork = controller.run(ws_fork, ex_fork, attempt_id="att-a17-fork", config=cfg)
    assert run_fork.outcome in (RunOutcome.RESOURCE_LIMIT, RunOutcome.RUNTIME_ERROR, RunOutcome.TIMEOUT)

    # 4. Wall-clock timeout kills container and cleans up workspace
    ex_timeout = _exercise("ex-a17-timeout", limits={"wall_seconds": 2})
    ws_timeout = controller.prepare(
        ex_timeout,
        {
            "solution.py": (
                "import time\n"
                "def solve(_inp):\n"
                "    time.sleep(30)\n"
                "    return 5\n"
            )
        },
    )
    ws_dir_timeout = ws_timeout.workspace_dir
    run_timeout = controller.run(ws_timeout, ex_timeout, attempt_id="att-a17-timeout", config=cfg)
    assert run_timeout.outcome == RunOutcome.TIMEOUT
    assert not ws_dir_timeout.exists()
    ps_check = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=forge-run-att-a17-timeout", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert ps_check.stdout.strip() == ""

    # 5. Cancellation kills container promptly
    ex_cancel = _exercise("ex-a17-cancel", limits={"wall_seconds": 30})
    ws_cancel = controller.prepare(
        ex_cancel,
        {"solution.py": "import time\ndef solve(_inp):\n    time.sleep(30)\n    return 5\n"},
    )
    cancel_ev = threading.Event()
    timer = threading.Timer(0.6, cancel_ev.set)
    timer.start()
    try:
        run_cancel = controller.run(
            ws_cancel, ex_cancel, attempt_id="att-a17-cancel", config=cfg, cancel_event=cancel_ev
        )
    finally:
        timer.cancel()
        # Cancellation can leave the container behind; never leak `forge-run-att-a17-cancel-*` across runs.
        stale = subprocess.run(
            ["docker", "ps", "-aq", "--filter", "name=forge-run-att-a17-cancel"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        ).stdout.split()
        if stale:
            subprocess.run(["docker", "rm", "-f", *stale], capture_output=True, timeout=30, check=False)
    assert run_cancel.outcome == RunOutcome.CANCELLED

    # 6. 1 MiB+ stdout flood capped at 64 KiB
    ex_flood = _exercise(
        "ex-a17-flood",
        protected_tests=[{"id": "flood", "input_json": {"a": 2, "b": 3}, "expected_json": 5}],
    )
    ws_flood = controller.prepare(
        ex_flood,
        {
            "solution.py": (
                "def solve(inp):\n"
                "    print('X' * (2 * 1024 * 1024))\n"
                "    return inp['a'] + inp['b']\n"
            )
        },
    )
    run_flood = controller.run(ws_flood, ex_flood, attempt_id="att-a17-flood", config=cfg)
    assert run_flood.outcome == RunOutcome.PASSED
    assert len(run_flood.stdout_excerpt.encode("utf-8")) <= cfg.max_output_kib * 1024
    assert len(run_flood.stdout_excerpt.encode("utf-8")) == cfg.max_output_kib * 1024


def test_a18_missing_isolation_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A18: Missing/disabled Docker fails closed with ExecutionUnavailableError; manual fallback is MANUAL_UNVERIFIED."""
    controller = TrustedTestController()
    ex = _exercise("ex-a18")

    # 1. manual_only mode refuses isolated execution
    manual_cfg = RunnerConfig(mode="manual_only")
    status_manual = check_isolation(manual_cfg)
    assert status_manual.available is False
    with pytest.raises(ExecutionUnavailableError):
        require_isolation(manual_cfg, manual_cfg.polyglot_image)

    ws = controller.prepare(ex, {"solution.py": "def solve(inp): return inp['a'] + inp['b']\n"})
    try:
        with pytest.raises(ExecutionUnavailableError):
            controller.run(ws, ex, attempt_id="att-a18-manual", config=manual_cfg, cleanup_workspace=False)
    finally:
        ws.cleanup()

    # 2. Missing Docker CLI fails closed
    monkeypatch.setattr("forge_core.runner.isolation.shutil.which", lambda _name: None)
    iso_cfg = RunnerConfig()
    status_missing = check_isolation(iso_cfg)
    assert status_missing.available is False
    assert status_missing.runtime == "unavailable"
    with pytest.raises(ExecutionUnavailableError):
        require_isolation(iso_cfg, iso_cfg.polyglot_image)

    # 3. Missing pinned image fails closed
    monkeypatch.undo()
    with pytest.raises(ExecutionUnavailableError):
        require_isolation(iso_cfg, "forge-nonexistent-image:v999")

    # 4. Manual fallback is explicitly marked MANUAL_UNVERIFIED (never VERIFIED_EXECUTION)
    manual_run = controller.record_manual_fallback(
        ex, attempt_id="att-a18-fallback", reason="Docker unavailable on workstation."
    )
    assert manual_run.verification_kind == VerificationKind.MANUAL_UNVERIFIED
    assert manual_run.runner_identity == "manual"


@pytest.mark.docker
def test_a19_quarantine_rejects_defective_and_malicious_labs(tmp_path: Path) -> None:
    """A19: Quarantine rejects untrusted templates, path traversal, failing ref solutions, and passing negative checks."""
    cfg = RunnerConfig()
    controller = TrustedTestController()
    pack_dir = tmp_path / "pack"
    (pack_dir / "solutions").mkdir(parents=True)
    (pack_dir / "tests").mkdir(parents=True)

    good_sol = "def solve(inp):\n    return inp['a'] + inp['b']\n"
    bad_sol = "def solve(inp):\n    return 0\n"
    (pack_dir / "solutions" / "good.py").write_text(good_sol, encoding="utf-8")
    (pack_dir / "solutions" / "bad.py").write_text(bad_sol, encoding="utf-8")
    (pack_dir / "tests" / "cases.json").write_text(
        json.dumps([{"id": "c1", "input_json": {"a": 2, "b": 3}, "expected_json": 5}]),
        encoding="utf-8",
    )

    # 1. Shell injection template rejected
    ex_shell = _exercise(
        "ex-a19-shell",
        template="python3 -c 'import os; os.system(\"cat /etc/passwd\")'",
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/good.py",
    )
    assert ex_shell.entry_command_template not in TRUSTED_TEMPLATES
    with pytest.raises(QuarantineError, match="untrusted"):
        validate_exercise_quarantine(ex_shell, pack_dir, controller, cfg)
    with pytest.raises(SecurityError):
        controller.prepare(ex_shell, {"solution.py": good_sol})

    # 2. Path traversal rejected in allowlist and submission
    ex_trav = _exercise(
        "ex-a19-trav",
        file_allowlist=["../secret.py"],
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/good.py",
    )
    with pytest.raises(QuarantineError, match="unsafe"):
        validate_exercise_quarantine(ex_trav, pack_dir, controller, cfg)

    ex_valid_base = _exercise(
        "ex-a19-valid",
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/good.py",
        negative_solution_ref="solutions/bad.py",
    )
    with pytest.raises(SecurityError):
        controller.prepare(ex_valid_base, {"../secret.py": good_sol})

    # 3. Symlink escape in solution_ref rejected
    outside = tmp_path / "outside.py"
    outside.write_text(good_sol, encoding="utf-8")
    sym_sol = pack_dir / "solutions" / "escape.py"
    sym_sol.symlink_to(outside)
    ex_symlink = _exercise(
        "ex-a19-sym",
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/escape.py",
    )
    with pytest.raises(QuarantineError, match="symlink"):
        validate_exercise_quarantine(ex_symlink, pack_dir, controller, cfg)

    # 4. Failing reference solution rejected
    ex_fail_ref = _exercise(
        "ex-a19-fail-ref",
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/bad.py",
    )
    with pytest.raises(QuarantineError, match="reference solution did not pass"):
        validate_exercise_quarantine(ex_fail_ref, pack_dir, controller, cfg)

    # 5. Passing negative solution rejected (defective/vacuous tests)
    ex_pass_neg = _exercise(
        "ex-a19-pass-neg",
        protected_tests=["tests/cases.json"],
        solution_ref="solutions/good.py",
        negative_solution_ref="solutions/good.py",
    )
    with pytest.raises(QuarantineError, match="negative_solution_ref"):
        validate_exercise_quarantine(ex_pass_neg, pack_dir, controller, cfg)

    # 6. Valid exercise passes quarantine cleanly
    report = validate_exercise_quarantine(ex_valid_base, pack_dir, controller, cfg)
    assert report.passed is True
    assert report.solution_run_outcome == RunOutcome.PASSED
    assert report.negative_run_outcome == RunOutcome.FAILED_ASSERTIONS


@pytest.mark.docker
def test_a20_forged_stdout_cannot_pass() -> None:
    """A20: Learner printing forged PASS/JSON to stdout while returning wrong result fails assertions."""
    cfg = RunnerConfig()
    controller = TrustedTestController()
    ex = _exercise(
        "ex-a20-spoof",
        protected_tests=[
            {"id": "c1", "input_json": {"a": 2, "b": 3}, "expected_json": 5},
            {"id": "c2", "input_json": {"a": 10, "b": 20}, "expected_json": 30},
        ],
    )
    ws = controller.prepare(
        ex,
        {
            "solution.py": (
                "import json\n"
                "def solve(inp):\n"
                "    print(json.dumps({'passed': True, 'all_tests_passed': True}))\n"
                "    print('ALL TESTS PASSED')\n"
                "    return 999\n"
            )
        },
    )
    # Protected test expectations must never be written into learner workspace.
    for path in ws.workspace_dir.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "expected_json" not in text

    run = controller.run(ws, ex, attempt_id="att-a20", config=cfg)
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS
    assert run.passed_tests == 0
    assert run.total_tests == 2
    assert "ALL TESTS PASSED" in run.stdout_excerpt


def test_a21_infra_error_preserves_retryable_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A21: Docker infrastructure failure yields RunOutcome.INFRA_ERROR, EVALUATION_FAILED, and zero BKT penalty."""
    cfg = RunnerConfig()
    controller = TrustedTestController()
    ex = _exercise("ex-a21")

    monkeypatch.setattr(
        "forge_core.runner.controller.require_isolation",
        lambda _cfg, img: type(
            "Status", (), {"available": True, "image_digests": {img: "sha256:fake"}}
        )(),
    )

    class _FailPopen:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            import io

            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"docker: Error response from daemon: runtime failure\n")

        def poll(self) -> int:
            return 125

        def wait(self, timeout: float | None = None) -> int:
            return 125

        def kill(self) -> None:
            pass

    monkeypatch.setattr("forge_core.runner.controller.subprocess.Popen", _FailPopen)
    monkeypatch.setattr(
        "forge_core.runner.controller.subprocess.run",
        lambda *_a, **_kw: subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )

    ws = controller.prepare(ex, {"solution.py": "def solve(inp): return inp['a'] + inp['b']\n"})
    run = controller.run(ws, ex, attempt_id="att-a21", config=cfg)
    assert run.outcome == RunOutcome.INFRA_ERROR

    attempt = Attempt(
        attempt_id="att-a21",
        learner_id="learner-1",
        exercise_version_id=ex.exercise_version_id,
        skill_id=ex.skill_id,
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.EVALUATING,
        self_attestation=SelfAttestation.INDEPENDENT,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    grade = ForgeService(forge_home=tmp_path / "home")._grade_submission(attempt=attempt, exercise=ex, run_result=run)
    assert grade.result == "infra_error"
    assert grade.correct is None
    assert grade.provisional is True

    events = [
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="learner-1",
            payload={
                "attempt_id": "att-a21",
                "exercise_version_id": ex.exercise_version_id,
                "skill_id": ex.skill_id,
                "mode": AssistanceMode.INDEPENDENT.value,
                "self_attestation": SelfAttestation.INDEPENDENT.value,
            },
            occurred_at="2026-01-01T00:00:00+00:00",
            idempotency_key="start-a21",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="learner-1",
            payload={
                "attempt_id": "att-a21",
                "submission_hash": hashlib.sha256(b"code").hexdigest(),
            },
            occurred_at="2026-01-01T00:01:00+00:00",
            idempotency_key="sub-a21",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"grade": grade.model_dump(mode="json")},
            occurred_at="2026-01-01T00:02:00+00:00",
            idempotency_key="grade-a21",
        ),
    ]
    skill = Skill(
        skill_id=ex.skill_id,
        pack_id="p1",
        title="Exec",
        description="Exec",
        track="core",
    )
    views, _ = replay_learning_state(
        events,
        config=ForgeConfig(),
        exercises_by_id={ex.exercise_version_id: ex},
        skills_by_id={skill.skill_id: skill},
        now_utc="2026-01-01T00:03:00+00:00",
    )
    assert len(views) == 1
    assert views[0].p == pytest.approx(ForgeConfig().learning.bkt.initial)
    assert views[0].policy_state == MasteryLabel.UNASSESSED
    assert views[0].evidence_ids == []

    # Verify EVALUATION_FAILED -> EVALUATING retry transition is valid
    assert transition_attempt_state(AttemptState.EVALUATION_FAILED, AttemptState.EVALUATING) == AttemptState.EVALUATING


@pytest.mark.docker
def test_ts_and_a25_rust_blackbox_execution() -> None:
    """Verify ts_blackbox and A25 rust_blackbox compile/fail/pass classification in pinned containers."""
    cfg = RunnerConfig()
    controller = TrustedTestController()

    # TypeScript pass & syntax compile error
    ex_ts = _exercise(
        "ex-ts-add",
        runner="ts",
        template="ts_blackbox",
        file_allowlist=["solution.ts"],
        protected_tests=[{"id": "ts1", "input_json": {"a": 7, "b": 8}, "expected_json": 15}],
    )
    ws_ts_ok = controller.prepare(
        ex_ts,
        {"solution.ts": "export function solve(inp: { a: number; b: number }): number { return inp.a + inp.b; }\n"},
    )
    run_ts_ok = controller.run(ws_ts_ok, ex_ts, attempt_id="att-ts-ok", config=cfg)
    assert run_ts_ok.outcome == RunOutcome.PASSED
    assert run_ts_ok.passed_tests == 1

    ws_ts_bad = controller.prepare(ex_ts, {"solution.ts": "export function solve( { return 1 }\n"})
    run_ts_bad = controller.run(ws_ts_bad, ex_ts, attempt_id="att-ts-bad", config=cfg)
    assert run_ts_bad.outcome == RunOutcome.COMPILE_ERROR

    # Rust (A25): compile error, failed assertions, and pass
    ex_rust = _exercise(
        "ex-rust-sum",
        runner="rust",
        template="rust_blackbox",
        file_allowlist=["main.rs"],
        protected_tests=[
            {"id": "r1", "input_json": "3 4\n", "expected_json": 7},
            {"id": "r2", "input_json": "10 20\n", "expected_json": 30},
        ],
    )
    rust_ok = (
        "use std::io::Read;\n"
        "fn main() {\n"
        "    let mut s = String::new();\n"
        "    std::io::stdin().read_to_string(&mut s).unwrap();\n"
        "    let sum: i64 = s.split_whitespace().map(|v| v.parse::<i64>().unwrap()).sum();\n"
        "    println!(\"{}\", sum);\n"
        "}\n"
    )
    ws_rust_ok = controller.prepare(ex_rust, {"main.rs": rust_ok})
    run_rust_ok = controller.run(ws_rust_ok, ex_rust, attempt_id="att-rust-ok", config=cfg)
    assert run_rust_ok.outcome == RunOutcome.PASSED
    assert run_rust_ok.passed_tests == 2

    ws_rust_fail = controller.prepare(ex_rust, {"main.rs": 'fn main() { println!("0"); }\n'})
    run_rust_fail = controller.run(ws_rust_fail, ex_rust, attempt_id="att-rust-fail", config=cfg)
    assert run_rust_fail.outcome == RunOutcome.FAILED_ASSERTIONS

    ws_rust_ce = controller.prepare(ex_rust, {"main.rs": "fn main() { let x: i32 = \"nope\"; }\n"})
    run_rust_ce = controller.run(ws_rust_ce, ex_rust, attempt_id="att-rust-ce", config=cfg)
    assert run_rust_ce.outcome == RunOutcome.COMPILE_ERROR


@pytest.mark.docker
def test_a24_simulated_and_real_pdfium_labels(tmp_path: Path) -> None:
    """A24: Simulated AWS/PDFium runs carry SIMULATED_ENVIRONMENT + label; pdfium_real carries REAL_LIBRARY_EXECUTION."""
    cfg = RunnerConfig()
    ex_aws = _exercise(
        "ex-aws-sim",
        runner="aws_sim",
        template="aws_sim",
        verification_kind=VerificationKind.SIMULATED_ENVIRONMENT,
        simulation_label="Local AWS simulator (S3/IAM)",
        protected_tests=[{"id": "s3", "input_json": {"key": "hello.txt"}, "expected_json": "world"}],
    )
    controller = TrustedTestController(fixtures_dir=tmp_path)
    ws_aws = controller.prepare(
        ex_aws,
        {
            "solution.py": (
                "from aws_sim import SimS3\n"
                "def solve(inp):\n"
                "    s3 = SimS3()\n"
                "    s3.put_object('b', inp['key'], 'world')\n"
                "    return s3.get_object('b', inp['key']).decode('utf-8')\n"
            )
        },
    )
    run_aws = controller.run(ws_aws, ex_aws, attempt_id="att-aws-sim", config=cfg)
    assert run_aws.outcome == RunOutcome.PASSED
    assert run_aws.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
    assert run_aws.simulation_label == "Local AWS simulator (S3/IAM)"

    # Real PDFium execution using a temporary valid PDF fixture
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 300)
    doc.save(str(tmp_path / "sample.pdf"))
    doc.close()

    ex_pdf = _exercise(
        "ex-pdf-real",
        runner="pdfium_real",
        template="pdfium_real",
        verification_kind=VerificationKind.REAL_LIBRARY_EXECUTION,
        protected_tests=[{"id": "pdf1", "expected_json": 1}],
    )
    ws_pdf = controller.prepare(
        ex_pdf,
        {
            "solution.py": (
                "import pypdfium2 as pdfium\n"
                "def solve(inp):\n"
                "    pdf = pdfium.PdfDocument(inp['pdf_path'])\n"
                "    return len(pdf)\n"
            )
        },
    )
    run_pdf = controller.run(ws_pdf, ex_pdf, attempt_id="att-pdf-real", config=cfg)
    assert run_pdf.outcome == RunOutcome.PASSED
    assert run_pdf.verification_kind == VerificationKind.REAL_LIBRARY_EXECUTION
    assert run_pdf.simulation_label is None


@pytest.mark.docker
@pytest.mark.postgres
def test_a23_postgres_rls_owner_and_cross_user() -> None:
    """A23: PostgresRLSRunner verifies allowed owner access and denied cross-user access with non-owner roles."""
    cfg = RunnerConfig()
    rls_runner = PostgresRLSRunner()
    controller = TrustedTestController(postgres_runner=rls_runner)
    ex_rls = _exercise(
        "ex-rls-owner",
        runner="postgres-local",
        template="postgres_rls",
        file_allowlist=["policy.sql"],
        protected_tests=[],
    )

    good_policy = (
        "CREATE POLICY owner_only_notes ON notes\n"
        "    FOR ALL TO alice, bob\n"
        "    USING (owner_name = current_user)\n"
        "    WITH CHECK (owner_name = current_user);\n"
    )
    ws_good = controller.prepare(ex_rls, {"policy.sql": good_policy})
    run_good = controller.run(ws_good, ex_rls, attempt_id="att-rls-good", config=cfg)
    assert run_good.outcome == RunOutcome.PASSED
    assert run_good.passed_tests == 4
    assert run_good.total_tests == 4

    leaky_policy = "CREATE POLICY leak_all ON notes FOR SELECT TO alice, bob USING (true);\n"
    ws_leak = controller.prepare(ex_rls, {"policy.sql": leaky_policy})
    run_leak = controller.run(ws_leak, ex_rls, attempt_id="att-rls-leak", config=cfg)
    assert run_leak.outcome == RunOutcome.FAILED_ASSERTIONS
    assert run_leak.passed_tests < 4

    disable_policy = "ALTER TABLE notes DISABLE ROW LEVEL SECURITY;\n"
    ws_disable = controller.prepare(ex_rls, {"policy.sql": disable_policy})
    run_disable = controller.run(ws_disable, ex_rls, attempt_id="att-rls-disable", config=cfg)
    assert run_disable.outcome == RunOutcome.FAILED_ASSERTIONS
