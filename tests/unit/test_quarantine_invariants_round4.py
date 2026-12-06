"""Round-4: agent-exercise quarantine invariants (shape, starter overlay, starter + no-op must fail assertions)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from forge_core.config import RunnerConfig
from forge_core.domain import ExerciseKind, VerificationKind
from forge_core.domain.models import ContentOrigin, RunOutcome
from forge_core.errors import QuarantineError
from forge_core.learning import CurriculumExercise
from forge_core.runner import TrustedTestController, validate_exercise_quarantine
from test_curriculum_integrity_fixes import _run

PY_WRONG = "def solve(x):\n    return -1  # wrong\n"
PY_OK = "def solve(x):\n    return x  # correct\n"
TS_WRONG = "export function solve(x: number) { return -1; } // wrong\n"
TS_OK = "export function solve(x: number) { return x; } // correct\n"
SQL_WRONG = "SELECT 2; -- wrong\n"
SQL_OK = "SELECT 1; -- correct\n"

CASES: dict[str, tuple[str, str, str, str, list[dict[str, Any]]]] = {
    "python_blackbox": ("python_blackbox", "solution.py", PY_WRONG, PY_OK, [{"id": "c", "input_json": 1, "expected_json": 1}]),
    "ts_blackbox": ("ts_blackbox", "solution.ts", TS_WRONG, TS_OK, [{"id": "c", "input_json": 1, "expected_json": 1}]),
    "postgres_rls": ("postgres_rls", "solution.sql", SQL_WRONG, SQL_OK, [{"role": "app", "sql": "SELECT 1"}]),
}


def _exercise(
    template: str,
    allowlist: list[str],
    starter: dict[str, str],
    tests: list[dict[str, Any]],
) -> CurriculumExercise:
    return CurriculumExercise(
        exercise_version_id="ex-r4@1",
        exercise_id="ex-r4",
        skill_id="core.exec",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner="python",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Implement solve.",
        fixture_hash="f",
        test_hash="t",
        rubric_hash="r",
        file_allowlist=allowlist,
        entry_command_template=template,
        protected_tests=tests,
        starter_files=starter,
        origin=ContentOrigin.AGENT,
    )


def _controller(monkeypatch: pytest.MonkeyPatch, *, vacuous: bool = False) -> tuple[TrustedTestController, list[Path]]:
    """Real prepare; fake run reading the materialized workspace. A vacuous suite never fails assertions."""
    controller = TrustedTestController()
    workspaces: list[Path] = []
    real_prepare = controller.prepare

    def prepare(ex: Any, files: Any, **kw: Any) -> Any:
        ws = real_prepare(ex, files, **kw)
        workspaces.append(ws.workspace_dir)
        return ws

    def run(ws: Any, ex: Any, *, attempt_id: str, **_kw: object) -> Any:
        texts = [p.read_text(encoding="utf-8") for p in sorted(ws.workspace_dir.rglob("*")) if p.is_file()]
        entry = (ws.workspace_dir / ws.entry_file).read_text(encoding="utf-8")
        if any("raise" in t for t in texts):
            outcome = RunOutcome.RUNTIME_ERROR
        elif "correct" in entry or vacuous:
            outcome = RunOutcome.PASSED
        else:
            outcome = RunOutcome.FAILED_ASSERTIONS
        return _run(outcome, ex, attempt_id)

    monkeypatch.setattr(controller, "prepare", prepare)
    monkeypatch.setattr(controller, "run", run)
    return controller, workspaces


def _validate(ex: CurriculumExercise, controller: TrustedTestController, reference: dict[str, str], **kw: Any) -> Any:
    return validate_exercise_quarantine(ex, None, controller, RunnerConfig(), solution_files=reference, **kw)


@pytest.mark.parametrize("template", sorted(CASES))
def test_honest_exercise_passes_and_cleans_up(monkeypatch: pytest.MonkeyPatch, template: str) -> None:
    tpl, entry, wrong, ok, tests = CASES[template]
    controller, workspaces = _controller(monkeypatch)
    ex = _exercise(tpl, [entry], {entry: wrong}, tests)
    report = _validate(ex, controller, {entry: ok})
    assert {"starter_fails_assertions", "noop_fails_assertions"} <= set(report.checks)
    assert len(workspaces) == 3
    assert not any(path.exists() for path in workspaces)


def test_identical_starter_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    ex = _exercise("python_blackbox", ["solution.py"], {"solution.py": PY_OK}, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="equal the reference"):
        _validate(ex, controller, {"solution.py": PY_OK})


def test_missing_starter_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    ex = _exercise("python_blackbox", ["solution.py"], {}, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="starter_files"):
        _validate(ex, controller, {"solution.py": PY_OK}, negative_solution_files={"solution.py": PY_WRONG})


def test_negative_solution_cannot_replace_starter_check(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    # Starter crashes: tests were never evaluated, so a failing negative_solution must not rescue it.
    ex = _exercise("python_blackbox", ["solution.py"], {"solution.py": "raise SystemExit\n"}, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="starter case must fail assertions"):
        _validate(ex, controller, {"solution.py": PY_OK}, negative_solution_files={"solution.py": PY_WRONG})


def test_entry_file_mismatch_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    ex = _exercise("python_blackbox", ["solution.py", "broken.py"], {"broken.py": PY_WRONG}, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="entry file"):
        _validate(ex, controller, {"solution.py": PY_OK})


def test_poison_file_omitted_from_reference_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)
    starter = {"solution.py": PY_OK, "trap.py": "raise RuntimeError('trap')\n"}
    ex = _exercise("python_blackbox", ["solution.py", "trap.py"], starter, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="drops starter files"):
        _validate(ex, controller, {"solution.py": PY_OK})


def test_prepare_overlays_starter_so_files_cannot_be_deleted() -> None:
    starter = {"solution.py": PY_WRONG, "trap.py": "raise RuntimeError('trap')\n"}
    ex = _exercise("python_blackbox", ["solution.py", "trap.py"], starter, CASES["python_blackbox"][4])
    ws = TrustedTestController().prepare(ex, {"solution.py": PY_OK})
    try:
        assert sorted(ws.files) == ["solution.py", "trap.py"]
        assert (ws.workspace_dir / "trap.py").read_text(encoding="utf-8") == starter["trap.py"]
        assert (ws.workspace_dir / "solution.py").read_text(encoding="utf-8") == PY_OK
    finally:
        ws.cleanup()


@pytest.mark.parametrize("template", sorted(CASES))
def test_blank_starter_entry_with_vacuous_tests_is_rejected(monkeypatch: pytest.MonkeyPatch, template: str) -> None:
    tpl, entry, _wrong, ok, tests = CASES[template]
    controller, _ = _controller(monkeypatch, vacuous=True)
    ex = _exercise(tpl, [entry], {entry: "  \n"}, tests)
    with pytest.raises(QuarantineError, match="blank"):
        _validate(ex, controller, {entry: ok})


def test_vacuous_tests_fail_the_noop_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    controller, _ = _controller(monkeypatch)

    def run(ws: Any, ex: Any, *, attempt_id: str, **_kw: object) -> Any:
        entry = (ws.workspace_dir / ws.entry_file).read_text(encoding="utf-8")
        wrong = "wrong" in entry and "return None" not in entry  # only the starter fails; the no-op "passes"
        return _run(RunOutcome.FAILED_ASSERTIONS if wrong else RunOutcome.PASSED, ex, attempt_id)

    monkeypatch.setattr(controller, "run", run)
    ex = _exercise("python_blackbox", ["solution.py"], {"solution.py": PY_WRONG}, CASES["python_blackbox"][4])
    with pytest.raises(QuarantineError, match="noop case must fail assertions"):
        _validate(ex, controller, {"solution.py": PY_OK})
