"""Round-3 review fixes: entry-file quarantine bypass, legacy downgrade marker, topic recheck."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from forge_core.config import RunnerConfig
from forge_core.domain import ExerciseKind, VerificationKind
from forge_core.domain.models import ContentOrigin, ExerciseVersion, RunOutcome
from forge_core.errors import NotFoundError, QuarantineError, ValidationError
from forge_core.learning import CurriculumExercise
from forge_core.runner import TrustedTestController, validate_exercise_quarantine
from forge_core.services import ForgeService
from test_curriculum_integrity_fixes import _run, _svc_with_skill

VACUOUS_CASE = {"id": "c1", "input_json": {"x": 1}, "expected_json": None}
REFERENCE = {"solution.py": "def solve(x):\n    pass\n"}
BROKEN = "def solve(x):\n    return -1  # wrong\n"


def _agent_exercise(allowlist: list[str], starter: dict[str, str]) -> CurriculumExercise:
    return CurriculumExercise(
        exercise_version_id="ex-r3@1",
        exercise_id="ex-r3",
        skill_id="core.exec",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner="python",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Implement solve(x).",
        fixture_hash="f",
        test_hash="t",
        rubric_hash="r",
        file_allowlist=allowlist,
        entry_command_template="python_blackbox",
        protected_tests=[VACUOUS_CASE],
        starter_files=starter,
        origin=ContentOrigin.AGENT,
    )


def _entry_running_controller(monkeypatch: pytest.MonkeyPatch) -> tuple[TrustedTestController, list[Path]]:
    """Real prepare; fake run that 'executes' only the entry file (raise => runtime error)."""
    controller = TrustedTestController()
    workspaces: list[Path] = []
    real_prepare = controller.prepare

    def prepare(ex: Any, files: Any, **kw: Any) -> Any:
        ws = real_prepare(ex, files, **kw)
        workspaces.append(ws.workspace_dir)
        return ws

    def run(ws: Any, ex: Any, *, attempt_id: str, **_kw: object) -> Any:
        text = (ws.workspace_dir / ws.entry_file).read_text(encoding="utf-8")
        wrong = "wrong" in text or "return None" in text
        return _run(RunOutcome.FAILED_ASSERTIONS if wrong else RunOutcome.PASSED, ex, attempt_id)

    monkeypatch.setattr(controller, "prepare", prepare)
    monkeypatch.setattr(controller, "run", run)
    return controller, workspaces


def test_starter_missing_entry_file_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _agent_exercise(["solution.py", "broken.py"], {"broken.py": BROKEN})
    controller, _ = _entry_running_controller(monkeypatch)
    with pytest.raises(QuarantineError):
        validate_exercise_quarantine(ex, None, controller, RunnerConfig(), solution_files=REFERENCE)


def test_reference_missing_entry_file_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _agent_exercise(["broken.py", "solution.py"], {"broken.py": BROKEN, "solution.py": REFERENCE["solution.py"]})
    controller, _ = _entry_running_controller(monkeypatch)
    with pytest.raises(QuarantineError):
        validate_exercise_quarantine(ex, None, controller, RunnerConfig(), solution_files=REFERENCE)


def test_quarantine_cleans_up_workspaces(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _agent_exercise(["solution.py"], {"solution.py": BROKEN})
    controller, workspaces = _entry_running_controller(monkeypatch)
    validate_exercise_quarantine(ex, None, controller, RunnerConfig(), solution_files=REFERENCE)
    assert len(workspaces) == 3
    assert not any(path.exists() for path in workspaces)


def test_prepare_rejects_executable_submission_without_entry_file() -> None:
    ex = _agent_exercise(["solution.py", "helper.py"], {})
    with pytest.raises(ValidationError, match="solution.py"):
        TrustedTestController().prepare(ex, {"helper.py": "x = 1\n"})


# A2 ---------------------------------------------------------------------------------------------


def _insert_legacy(svc: ForgeService, evid: str, kind: str, *, allowlist: str = "[]", starter: str | None = None) -> None:
    with svc.db.transaction() as conn:
        conn.execute(
            """INSERT INTO exercise_versions (
                   exercise_version_id, exercise_id, skill_id, skill_version, version, kind, difficulty,
                   expected_minutes, runner, verification_kind, prompt, starter_code, hints, rubric, fixture_hash,
                   test_hash, rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall, origin,
                   file_allowlist)
               VALUES (?, ?, 's.old', 1, 1, ?, 2, 10, 'manual', 'rubric_only', 'P', ?, '{}', '{}', 'f', 't', 'r',
                       'validated', 0, 0, 0, 'legacy_pack', ?)""",
            (evid, evid.split("@")[0], kind, starter, allowlist),
        )


def _legacy_svc(tmp_path: Path) -> ForgeService:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.init_workspace()
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO skills (skill_id, pack_id, title, description, track, current_version, is_practical, origin) "
            "VALUES ('s.old', 'p', 'T', 'D', 'p', 1, 1, 'legacy_pack')"
        )
        conn.execute(
            """INSERT INTO skill_versions (skill_version_id, skill_id, version, objectives, prerequisite_ids,
                   sources, misconceptions, content_hash)
               VALUES ('s.old@1', 's.old', 1, '["conceptual"]', '[]', '[]', '[]', 'h')"""
        )
    _insert_legacy(svc, "old-transfer@1", "transfer", starter="diff --git")
    _insert_legacy(svc, "old-impl@1", "implementation", allowlist='["solution.py"]')
    _insert_legacy(svc, "old-explain@1", "short_explanation")
    _insert_legacy(svc, "old-blank@1", "short_explanation", starter="")
    with svc.db.transaction() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '008%'")
    svc.db.migrate()
    return svc


def test_migration_008_marks_downgraded_legacy(tmp_path: Path) -> None:
    svc = _legacy_svc(tmp_path)
    status = {
        evid: svc._resolve_exercise(evid).quarantine_status
        for evid in ("old-transfer@1", "old-impl@1", "old-explain@1")
    }
    assert status["old-transfer@1"] == "downgraded_legacy"
    assert status["old-impl@1"] == "downgraded_legacy"
    assert status["old-explain@1"] == "validated"
    # Legacy manual exercises stored '' as starter_code; an empty starter is not code.
    assert svc._resolve_exercise("old-blank@1").quarantine_status == "validated"


def test_downgraded_legacy_excluded_from_session_and_interview(tmp_path: Path) -> None:
    svc = _legacy_svc(tmp_path)
    session = svc.start_session(budget_minutes=60, agent_client="claude-code")
    planned = {t["exercise_version_id"] for t in session["session"]["task_plan"]}
    assert planned.isdisjoint({"old-transfer@1", "old-impl@1"})
    offered = {s["exercise_version_id"] for s in svc.list_interview_scenarios()}
    assert offered.isdisjoint({"old-transfer@1", "old-impl@1"})
    started = svc.start_interview(topic="s.old")
    assert "old-transfer@1" not in str(started) and "old-impl@1" not in str(started)


# A3 ---------------------------------------------------------------------------------------------


def test_start_session_topic_recheck_with_empty_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    real_plan = svc.scheduler.plan

    def plan_then_purge(*a: Any, **k: Any) -> Any:
        plan = real_plan(*a, **k)
        with svc.db.transaction() as conn:
            conn.execute("DELETE FROM skills WHERE skill_id = 'py.algos'")
        return plan

    monkeypatch.setattr(svc.scheduler, "plan", plan_then_purge)
    with pytest.raises(NotFoundError):
        svc.start_session(budget_minutes=30, topic="py.algos", agent_client="claude-code")
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
