"""Behavior tests for review fixes on agent-authored curriculum: vacuous exercises, purge safety, recoverable submits."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge_core.domain.models import ExerciseVersion, Run, RunOutcome
from forge_core.errors import ForgeError, QuarantineError, ValidationError
from forge_core.services import ForgeService
from test_agent_curriculum_and_migration import _seed_legacy_pack_db

STARTER = {"solution.py": "def solve(data):\n    return []\n"}
REFERENCE = {"solution.py": "def solve(data):\n    return [0, 1]\n"}
PUBLIC = [{"id": "p1", "input_json": {"nums": [2, 7], "target": 9}, "expected_json": [0, 1]}]


def _run(outcome: RunOutcome, ex: ExerciseVersion, attempt_id: str) -> Run:
    return Run(
        run_id=f"run-{attempt_id}",
        attempt_id=attempt_id,
        runner_identity="fake-runner",
        fixture_version=ex.fixture_hash,
        suite_version=ex.test_hash,
        verification_kind=ex.verification_kind,
        simulation_label=ex.simulation_label,
        outcome=outcome,
        exit_reason="fake",
        passed_tests=1 if outcome == RunOutcome.PASSED else 0,
        total_tests=1,
        stdout_excerpt="",
        stderr_excerpt="",
        elapsed_ms=1,
        created_at="2026-06-01T12:00:00+00:00",
    )


def _install_fake_runner(svc: ForgeService, monkeypatch: pytest.MonkeyPatch, *, vacuous: bool) -> None:
    """Fake runner: a vacuous suite passes everything; an honest one fails the starter files."""

    def run(ws: Any, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
        starter_like = ws is not None and dict(ws) == dict(ex.starter_files)
        noop_like = any("return None" in text for text in dict(ws).values())
        outcome = RunOutcome.FAILED_ASSERTIONS if ((starter_like or noop_like) and not vacuous) else RunOutcome.PASSED
        return _run(outcome, ex, attempt_id)

    monkeypatch.setattr(svc.controller, "prepare", lambda ex, files, overlay_starter=True: {**(ex.starter_files if overlay_starter else {}), **files})
    monkeypatch.setattr(svc.controller, "run", run)


def _svc_with_skill(tmp_path: Path) -> ForgeService:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="claude-code", skill_id="py.algos", title="Algos", description="d", track="python")
    return svc


def _author(svc: ForgeService, **overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "agent_client": "claude-code",
        "skill_id": "py.algos",
        "exercise_id": "two-sum",
        "kind": "implementation",
        "prompt": "Return indices.",
        "runner": "python",
        "starter_files": STARTER,
        "public_tests": PUBLIC,
        "reference_solution": REFERENCE,
    }
    kwargs.update(overrides)
    return svc.create_exercise(**kwargs)


def test_vacuous_exercise_whose_starter_passes_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=True)
    with pytest.raises(QuarantineError, match="starter"):
        _author(svc)


def test_executable_exercise_without_negative_case_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    with pytest.raises(QuarantineError, match="require starter_files"):
        _author(svc, starter_files=None, file_allowlist=["solution.py"])


def test_submission_identical_to_starter_is_rejected_and_real_one_graded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    ex = _author(svc)
    att = svc.start_attempt(
        ex["exercise_version_id"], mode="independent", self_attestation="independent", agent_client="claude-code"
    )["attempt"]
    with pytest.raises(ValidationError, match="starter"):
        svc.submit_attempt(att["attempt_id"], submission_files=STARTER, agent_client="claude-code")
    res = svc.submit_attempt(att["attempt_id"], submission_files=REFERENCE, agent_client="claude-code")
    assert res["grade"]["result"] == "pass"


def test_submit_prepare_failure_leaves_attempt_recoverable_not_evaluating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    _install_fake_runner(svc, monkeypatch, vacuous=False)
    ex = _author(svc)
    att = svc.start_attempt(
        ex["exercise_version_id"], mode="independent", self_attestation="independent", agent_client="claude-code"
    )["attempt"]
    good_prepare = svc.controller.prepare

    def boom(_ex: object, _files: object, **_kw: object) -> None:
        raise ValidationError("bad workspace")

    monkeypatch.setattr(svc.controller, "prepare", boom)
    with pytest.raises(ValidationError):
        svc.submit_attempt(att["attempt_id"], submission_files=REFERENCE, agent_client="claude-code")
    assert svc.get_attempt(att["attempt_id"])["attempt"]["state"] == "active"

    monkeypatch.setattr(svc.controller, "prepare", good_prepare)
    res = svc.submit_attempt(att["attempt_id"], submission_files=REFERENCE, agent_client="claude-code")
    assert res["grade"]["result"] == "pass"


def test_hidden_test_case_size_and_allowlist_count_are_capped(tmp_path: Path) -> None:
    svc = _svc_with_skill(tmp_path)
    huge = [{"id": "h1", "input_json": {"blob": "x" * 200_000}, "expected_json": 1}]
    with pytest.raises(ValidationError, match="too large"):
        _author(svc, hidden_tests=huge)
    with pytest.raises(ValidationError, match="file_allowlist"):
        _author(svc, file_allowlist=[f"f{i}.py" for i in range(200)])


def test_add_prerequisite_cycle_check_sees_edge_committed_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = _svc_with_skill(tmp_path)
    svc.upsert_skill(agent_client="claude-code", skill_id="py.b", title="B", description="d", track="python")
    original = svc.ensure_learner

    def racing_writer() -> Any:
        # Another writer commits the reverse edge after this call read its edge snapshot.
        with svc.db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO skill_prerequisites (skill_id, prerequisite_id) VALUES ('py.algos', 'py.b')")
        return original()

    monkeypatch.setattr(svc, "ensure_learner", racing_writer)
    with pytest.raises(ForgeError):
        svc.add_prerequisite(agent_client="claude-code", skill_id="py.b", prerequisite_id="py.algos")
    with svc.db.connection() as conn:
        edges = {tuple(r) for r in conn.execute("SELECT skill_id, prerequisite_id FROM skill_prerequisites")}
    assert ("py.b", "py.algos") not in edges


# ---------------------------------------------------------------------------
# Purge
# ---------------------------------------------------------------------------


def test_purge_never_deletes_attempt_started_during_backup_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    _seed_legacy_pack_db(svc, tmp_path)
    real_backup = svc.backup_data

    def backup_then_race(dest: Path | str) -> dict[str, Any]:
        out = real_backup(dest)
        svc.start_attempt(
            "legacy-ex-untouched-a@1", mode="independent", self_attestation="independent", agent_client="claude-code"
        )
        return out

    monkeypatch.setattr(svc, "backup_data", backup_then_race)
    svc.purge_preloaded_content(dry_run=False)
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM exercise_versions WHERE exercise_version_id = 'legacy-ex-untouched-a@1'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM skills WHERE skill_id = 'legacy.untouched.a'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE exercise_version_id = 'legacy-ex-untouched-a@1'").fetchone()[0] == 1


def test_purge_keeps_skills_referenced_by_prerequisites_objectives_and_task_plan(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    _seed_legacy_pack_db(svc, tmp_path)
    # Agent skill depends on a legacy skill; objectives and a session plan name two others.
    svc.add_prerequisite(agent_client="claude-code", skill_id="agent.go.context", prerequisite_id="legacy.untouched.a")
    svc.set_learning_objectives(
        agent_client="claude-code", objectives=[{"goal": "Learn B", "skill_ids": ["legacy.untouched.b"]}]
    )
    with svc.db.transaction() as conn:
        conn.execute(
            """INSERT INTO sessions (session_id, learner_id, budget_minutes, stage, state, task_plan, started_at, updated_at)
               SELECT 'sess-keep', learner_id, 30, 'diagnose', 'active', ?, '2026-06-01T12:00:00+00:00', '2026-06-01T12:00:00+00:00'
               FROM learners LIMIT 1""",
            (json.dumps([{"skill_id": "legacy.review.skill", "exercise_version_id": "legacy-ex-review@1"}]),),
        )
    result = svc.purge_preloaded_content(dry_run=False)
    assert "legacy.untouched.a" not in result["delete_skill_ids"]
    assert "legacy.untouched.b" not in result["delete_skill_ids"]
    assert "legacy-ex-review@1" not in result["delete_exercise_version_ids"]
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM skill_prerequisites WHERE prerequisite_id = 'legacy.untouched.a' AND skill_id = 'agent.go.context'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM skills WHERE skill_id IN ('legacy.untouched.a','legacy.untouched.b')").fetchone()[0] == 2


def test_noop_purge_writes_no_backup(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.init_workspace()
    result = svc.purge_preloaded_content(dry_run=False)
    assert result["backup_path"] is None
    backups = tmp_path / "home" / "backups"
    assert not backups.exists() or not list(backups.iterdir())


# ---------------------------------------------------------------------------
# Migration 005
# ---------------------------------------------------------------------------


def test_migration_005_marks_agent_exercises_and_downgrades_unrunnable_legacy_ones(tmp_path: Path) -> None:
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
        for evid, runner, allow, tests in (
            ("agent-made@1", "manual", "[]", "[]"),
            ("old-exec@1", "python", "[]", "[]"),
            ("old-ok@1", "python", '["a.py"]', '[{"id":"x","expected_json":1}]'),
        ):
            conn.execute(
                """INSERT INTO exercise_versions (
                       exercise_version_id, exercise_id, skill_id, skill_version, version, kind, difficulty,
                       expected_minutes, runner, verification_kind, prompt, hints, rubric, fixture_hash,
                       test_hash, rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall, origin,
                       file_allowlist, public_tests)
                   VALUES (?, ?, 's.old', 1, 1, 'implementation', 2, 10, ?, 'verified_execution', 'P', '{}', '{}',
                           'f', 't', 'r', 'validated', 0, 0, 0, 'legacy_pack', ?, ?)""",
                (evid, evid.split("@")[0], runner, allow, tests),
            )
        conn.execute("DELETE FROM schema_migrations WHERE filename LIKE '005%'")
    svc.db.migrate()
    with svc.db.connection() as conn:
        rows = {
            r["exercise_version_id"]: (r["origin"], r["runner"], r["verification_kind"])
            for r in conn.execute("SELECT exercise_version_id, origin, runner, verification_kind FROM exercise_versions")
        }
    assert rows["agent-made@1"][0] == "agent"
    assert rows["old-exec@1"][1:] == ("manual", "rubric_only")
    assert rows["old-ok@1"][1:] == ("python", "verified_execution")
