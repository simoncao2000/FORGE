"""Behavior tests for the round-2 review fixes on agent-authored curriculum."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge_core.domain.models import ExerciseVersion, Run, RunOutcome
from forge_core.errors import (
    ExecutionUnavailableError,
    ForgeError,
    NotFoundError,
    QuarantineError,
    StateTransitionError,
    ValidationError,
)
from forge_core.services import ForgeService
from test_curriculum_integrity_fixes import (
    PUBLIC,
    REFERENCE,
    STARTER,
    _author,
    _install_fake_runner,
    _run,
    _svc_with_skill,
)

NEGATIVE = {"solution.py": "def solve(data):\n    raise RuntimeError('broken')\n"}


def _install_runner(svc: ForgeService, monkeypatch: pytest.MonkeyPatch, failing: list[dict[str, str]]) -> None:
    """Fake runner that fails exactly the listed file sets and passes everything else."""

    def run(ws: Any, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
        bad = any(dict(ws) == dict(f) for f in failing) or any("return None" in t for t in dict(ws).values())
        return _run(RunOutcome.FAILED_ASSERTIONS if bad else RunOutcome.PASSED, ex, attempt_id)

    monkeypatch.setattr(svc.controller, "prepare", lambda ex, files, overlay_starter=True: {**(ex.starter_files if overlay_starter else {}), **files})
    monkeypatch.setattr(svc.controller, "run", run)


def _start(svc: ForgeService, exercise: dict[str, Any]) -> str:
    att = svc.start_attempt(
        exercise["exercise_version_id"], mode="independent", self_attestation="independent", agent_client="claude-code"
    )["attempt"]
    return att["attempt_id"]


# 1. negative_solution is an extra check, never a substitute for the starter checks


def test_negative_solution_does_not_bypass_starter_equals_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_runner(svc, monkeypatch, failing=[NEGATIVE])
    with pytest.raises(QuarantineError, match="starter"):
        _author(svc, starter_files=REFERENCE, negative_solution=NEGATIVE)


def test_negative_solution_does_not_bypass_missing_starter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_runner(svc, monkeypatch, failing=[NEGATIVE])
    with pytest.raises(QuarantineError, match="starter_files"):
        _author(svc, starter_files=None, file_allowlist=["solution.py"], negative_solution=NEGATIVE)


def test_negative_solution_does_not_bypass_passing_starter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_runner(svc, monkeypatch, failing=[NEGATIVE])  # starter passes => vacuous suite
    with pytest.raises(QuarantineError, match="starter"):
        _author(svc, starter_files=STARTER, negative_solution=NEGATIVE)


def test_honest_starter_plus_negative_solution_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_runner(svc, monkeypatch, failing=[NEGATIVE, STARTER])
    assert _author(svc, negative_solution=NEGATIVE)["created"] is True


# 2. unexpected run errors do not strand attempts in `evaluating`


def test_unexpected_runner_exception_marks_attempt_evaluation_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    ex = _author(svc)
    attempt_id = _start(svc, ex)

    def boom(*_a: object, **_k: object) -> Run:
        raise RuntimeError("container exploded")

    monkeypatch.setattr(svc.controller, "run", boom)
    with pytest.raises(RuntimeError, match="exploded"):
        svc.submit_attempt(attempt_id, submission_files=REFERENCE, agent_client="claude-code")
    assert svc.get_attempt(attempt_id)["attempt"]["state"] == "evaluation_failed"


def test_migration_006_moves_stuck_evaluating_attempts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    attempt_id = _start(svc, _author(svc))
    with svc.db.transaction() as conn:
        conn.execute("UPDATE attempts SET state = 'evaluating', submission_locked = 1 WHERE attempt_id = ?", (attempt_id,))
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '006%'")
    svc.db.migrate()
    assert svc.get_attempt(attempt_id)["attempt"]["state"] == "evaluation_failed"


# 3. allowlist is enforced before the attempt locks; retries keep every file


def test_disallowed_file_does_not_lock_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    ex = _author(svc)
    attempt_id = _start(svc, ex)
    monkeypatch.undo()  # real prepare enforces the allowlist
    _install_runner_only(svc, monkeypatch)
    with pytest.raises(ForgeError):
        svc.submit_attempt(
            attempt_id, submission_files={**REFERENCE, "evil.py": "print(1)"}, agent_client="claude-code"
        )
    assert svc.get_attempt(attempt_id)["attempt"]["state"] == "active"
    res = svc.submit_attempt(attempt_id, submission_files=REFERENCE, agent_client="claude-code")
    assert res["grade"]["result"] == "pass"


def _install_runner_only(svc: ForgeService, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(ws: Any, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
        ws.cleanup()
        return _run(RunOutcome.PASSED, ex, attempt_id)

    monkeypatch.setattr(svc.controller, "run", run)


def test_retry_after_evaluation_failure_keeps_every_submitted_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    starter = {"a.py": "A = 0\n", "b.py": "B = 0\n"}
    reference = {"a.py": "A = 1\n", "b.py": "B = 1\n"}
    seen: list[dict[str, str]] = []
    calls = {"n": 0}

    def run(ws: Any, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
        if attempt_id.startswith("quarantine"):
            return _run(RunOutcome.FAILED_ASSERTIONS if dict(ws) == starter or any("return None" in t for t in dict(ws).values()) else RunOutcome.PASSED, ex, attempt_id)
        calls["n"] += 1
        if calls["n"] == 1:
            raise ExecutionUnavailableError("no runtime")
        seen.append(dict(ws))
        return _run(RunOutcome.PASSED, ex, attempt_id)

    monkeypatch.setattr(svc.controller, "prepare", lambda ex, files, overlay_starter=True: {**(ex.starter_files if overlay_starter else {}), **files})
    monkeypatch.setattr(svc.controller, "run", run)
    ex = _author(svc, starter_files=starter, reference_solution=reference, file_allowlist=["a.py", "b.py"])
    attempt_id = _start(svc, ex)
    with pytest.raises(ExecutionUnavailableError):
        svc.submit_attempt(attempt_id, submission_files=reference, agent_client="claude-code")
    assert svc.get_attempt(attempt_id)["attempt"]["state"] == "evaluation_failed"
    svc.submit_attempt(attempt_id, agent_client="claude-code")
    assert seen == [reference]


# 4a. downgraded legacy executable exercises are not recommended


def test_downgraded_legacy_exercise_is_not_recommended(tmp_path: Path) -> None:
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
        conn.execute(
            """INSERT INTO exercise_versions (
                   exercise_version_id, exercise_id, skill_id, skill_version, version, kind, difficulty,
                   expected_minutes, runner, verification_kind, prompt, hints, rubric, fixture_hash,
                   test_hash, rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall, origin)
               VALUES ('old-exec@1', 'old-exec', 's.old', 1, 1, 'implementation', 2, 10, 'manual', 'rubric_only',
                       'P', '{}', '{}', 'f', 't', 'r', 'validated', 0, 0, 0, 'legacy_pack')"""
        )
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '008%'")
    svc.db.migrate()  # migration 008 marks it downgraded_legacy
    session = svc.start_session(budget_minutes=60, agent_client="claude-code")
    assert all(t["exercise_version_id"] != "old-exec@1" for t in session["session"]["task_plan"])
    # Still resolvable so open attempts can finish.
    assert svc._resolve_exercise("old-exec@1").runner == "manual"


# 4b. pre-004 transfer exercises survive a purge


def test_migration_006_protects_pre_004_transfer_exercises_from_purge(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.init_workspace()
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO skills (skill_id, pack_id, title, description, track, current_version, is_practical, origin) "
            "VALUES ('s.t', 'p', 'T', 'D', 'p', 1, 1, 'legacy_pack')"
        )
        conn.execute(
            """INSERT INTO skill_versions (skill_version_id, skill_id, version, objectives, prerequisite_ids,
                   sources, misconceptions, content_hash)
               VALUES ('s.t@1', 's.t', 1, '["conceptual"]', '[]', '[]', '[]', 'h')"""
        )
        conn.execute(
            """INSERT INTO exercise_versions (
                   exercise_version_id, exercise_id, skill_id, skill_version, version, kind, difficulty,
                   expected_minutes, runner, verification_kind, prompt, hints, rubric, fixture_hash,
                   test_hash, rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall, origin)
               VALUES ('ex-transfer-abc1234567@1', 'ex-transfer-abc1234567', 's.t', 1, 1, 'transfer', 3, 15,
                       'manual', 'rubric_only', 'P', '{}', '{}', 'f', 't', 'r', 'validated', 0, 1, 0, 'legacy_pack')"""
        )
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '006%'")
    svc.db.migrate()
    result = svc.purge_preloaded_content(dry_run=False)
    assert "ex-transfer-abc1234567@1" not in result["delete_exercise_version_ids"]
    assert svc._resolve_exercise("ex-transfer-abc1234567@1").origin.value == "agent"


# 5. starter-equality check: after state check, whitespace-normalized, every file


def test_whitespace_only_change_to_starter_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    attempt_id = _start(svc, _author(svc))
    padded = {"solution.py": STARTER["solution.py"].replace("\n", "\r\n") + "\r\n\r\n"}
    with pytest.raises(ValidationError, match="starter"):
        svc.submit_attempt(attempt_id, submission_files=padded, agent_client="claude-code")


def test_state_error_wins_over_starter_equality(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    attempt_id = _start(svc, _author(svc))
    svc.submit_attempt(attempt_id, submission_files=REFERENCE, agent_client="claude-code")
    with pytest.raises(StateTransitionError):
        svc.submit_attempt(attempt_id, submission_files=STARTER, agent_client="claude-code")


def test_changing_only_one_of_two_files_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    starter = {"a.py": "A = 0\n", "b.py": "B = 0\n"}
    reference = {"a.py": "A = 1\n", "b.py": "B = 1\n"}
    _install_runner(svc, monkeypatch, failing=[starter])
    ex = _author(svc, starter_files=starter, reference_solution=reference, file_allowlist=["a.py", "b.py"])
    attempt_id = _start(svc, ex)
    res = svc.submit_attempt(
        attempt_id, submission_files={"a.py": "A = 1\n", "b.py": "B = 0\n"}, agent_client="claude-code"
    )
    assert res["run"] is not None


# 6. prerequisite reads happen on the transaction connection


def test_add_prerequisite_does_not_open_extra_connections_inside_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    svc.upsert_skill(agent_client="claude-code", skill_id="py.b", title="B", description="d", track="python")
    reads: list[str] = []
    real_get, real_list = svc.repo.get, svc.repo.list
    monkeypatch.setattr(svc.repo, "get", lambda *a, **k: (reads.append("get"), real_get(*a, **k))[1])
    monkeypatch.setattr(svc.repo, "list", lambda *a, **k: (reads.append("list"), real_list(*a, **k))[1])
    real_ensure = svc.ensure_learner

    def ensure_then_reset() -> Any:
        learner = real_ensure()
        reads.clear()  # only reads after this point happen inside the write transaction
        return learner

    monkeypatch.setattr(svc, "ensure_learner", ensure_then_reset)
    svc.add_prerequisite(agent_client="claude-code", skill_id="py.b", prerequisite_id="py.algos")
    assert reads == []


def test_remove_prerequisite_reads_version_inside_transaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    svc.upsert_skill(agent_client="claude-code", skill_id="py.b", title="B", description="d", track="python")
    svc.add_prerequisite(agent_client="claude-code", skill_id="py.b", prerequisite_id="py.algos")
    original = svc.ensure_learner

    def racing_bump() -> Any:
        # A concurrent writer bumps py.b's version after this call started.
        monkeypatch.setattr(svc, "ensure_learner", original)
        svc.upsert_skill(agent_client="claude-code", skill_id="py.b", title="B2", description="d", track="python")
        return original()

    monkeypatch.setattr(svc, "ensure_learner", racing_bump)
    result = svc.remove_prerequisite(agent_client="claude-code", skill_id="py.b", prerequisite_id="py.algos")
    with svc.db.connection() as conn:
        versions = [r[0] for r in conn.execute("SELECT version FROM skill_versions WHERE skill_id = 'py.b' ORDER BY version")]
    assert versions == sorted(set(versions)) and result["skill_version"] == versions[-1]


# 7. caps


def test_allowlist_count_checked_before_iteration_and_nan_rejected(tmp_path: Path) -> None:
    svc = _svc_with_skill(tmp_path)
    with pytest.raises(ValidationError, match="file_allowlist"):
        _author(svc, file_allowlist=["../bad"] + [f"f{i}.py" for i in range(200)])
    nan_case = [{"id": "n", "input_json": {"x": float("nan")}, "expected_json": 1}]
    with pytest.raises(ValidationError, match="JSON"):
        _author(svc, public_tests=nan_case)


# 8. ids re-checked inside the write transaction


def test_set_learning_objectives_rechecks_skills_inside_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    original = svc.ensure_learner

    def purge_race() -> Any:
        with svc.db.transaction() as conn:
            conn.execute("DELETE FROM skills WHERE skill_id = 'py.algos'")
        return original()

    monkeypatch.setattr(svc, "ensure_learner", purge_race)
    with pytest.raises(NotFoundError):
        svc.set_learning_objectives(
            agent_client="claude-code", objectives=[{"goal": "g", "skill_ids": ["py.algos"]}]
        )


def test_start_session_rechecks_topic_inside_transaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    _author(svc)
    real_plan = svc.scheduler.plan

    def plan_then_purge(*a: Any, **k: Any) -> Any:
        plan = real_plan(*a, **k)
        with svc.db.transaction() as conn:  # concurrent purge after planning
            conn.execute("DELETE FROM skills WHERE skill_id = 'py.algos'")
        return plan

    monkeypatch.setattr(svc.scheduler, "plan", plan_then_purge)
    with pytest.raises(NotFoundError):
        svc.start_session(budget_minutes=30, agent_client="claude-code")
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
