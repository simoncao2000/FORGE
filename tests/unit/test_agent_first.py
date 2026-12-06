"""Agent-first service contract: agent attribution, handoff, and evidence integrity."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge_core.domain.models import MasteryLabel, VerificationKind
from forge_core.errors import NotFoundError, StateTransitionError, ValidationError
from forge_core.services import ForgeService

QUALITATIVE_EXERCISE = "backend-recall-transactions@1"


@pytest.fixture()
def svc(tmp_path: Path) -> ForgeService:
    service = ForgeService(forge_home=tmp_path / "home")
    service.upsert_skill(
        agent_client="agent-a",
        skill_id="backend.transactions.isolation",
        title="Transactions & Isolation",
        description="ACID properties and isolation anomalies.",
        track="backend",
    )
    service.create_exercise(
        agent_client="agent-a",
        skill_id="backend.transactions.isolation",
        exercise_id="backend-recall-transactions",
        kind="recall",
        prompt="Explain atomicity and isolation.",
        hints={"H1": "Recall what happens when a transaction aborts.", "H4": "Atomicity rolls back all changes."},
        rubric_criteria=["Defines atomicity", "Defines isolation"],
    )
    return service


def _submitted_qualitative(svc: ForgeService, *, agent: str = "agent-a", independent: bool = False) -> dict:
    session = svc.start_session(budget_minutes=30, agent_client=agent)["session"]
    attempt = svc.start_attempt(
        QUALITATIVE_EXERCISE,
        mode="independent" if independent else "practice",
        session_id=session["session_id"],
        self_attestation="independent" if independent else "unknown",
        agent_client=agent,
    )["attempt"]
    result = svc.submit_attempt(attempt["attempt_id"], submission_content="My own explanation.", agent_client=agent)
    return {"session": session, "attempt": attempt, "submit": result}


def test_agent_client_must_be_short_slug(svc: ForgeService) -> None:
    for bad in ("Claude Code", "", "x" * 41, "-codex", "codex;rm"):
        with pytest.raises(ValidationError):
            svc.start_session(agent_client=bad)


def test_qualitative_submit_waits_for_agent_proposal(svc: ForgeService) -> None:
    grade = _submitted_qualitative(svc)["submit"]["grade"]
    assert grade["result"] == "pending"
    assert grade["provisional"] is True
    assert grade["evidence_source"] == VerificationKind.MODEL_JUDGMENT.value


def test_agent_cannot_claim_verified_execution(svc: ForgeService) -> None:
    attempt_id = _submitted_qualitative(svc)["attempt"]["attempt_id"]
    for source in ("verified_execution", "real_library_execution", "bogus"):
        with pytest.raises(ValidationError):
            svc.propose_assessment(attempt_id, agent_client="agent-a", result="pass",
                                   feedback="ok", evidence_source=source)


def test_proposal_rejects_unknown_unsubmitted_closed_and_malformed(svc: ForgeService) -> None:
    with pytest.raises(NotFoundError):
        svc.propose_assessment("att-missing", agent_client="agent-a", result="pass", feedback="ok")

    session = svc.start_session(agent_client="agent-a")["session"]
    active = svc.start_attempt(QUALITATIVE_EXERCISE, session_id=session["session_id"])["attempt"]
    with pytest.raises(StateTransitionError):
        svc.propose_assessment(active["attempt_id"], agent_client="agent-a", result="pass", feedback="ok")

    done = _submitted_qualitative(svc)
    attempt_id = done["attempt"]["attempt_id"]
    with pytest.raises(ValidationError):
        svc.propose_assessment(attempt_id, agent_client="agent-a", result="pass", feedback="x" * 8001)
    with pytest.raises(ValidationError):
        svc.propose_assessment(attempt_id, agent_client="agent-a", result="maybe", feedback="ok")
    with pytest.raises(ValidationError):
        svc.propose_assessment(attempt_id, agent_client="agent-a", result="pass", feedback="ok",
                               criteria=[{"criterion_id": "c1", "passed": "yes"}])

    svc.advance_session_stage(done["session"]["session_id"], "schedule", allow_skip=True, complete=True)
    with pytest.raises(StateTransitionError):
        svc.propose_assessment(attempt_id, agent_client="agent-a", result="pass", feedback="ok")


def test_proposal_is_provisional_and_never_moves_mastery(svc: ForgeService) -> None:
    attempt_id = _submitted_qualitative(svc, independent=True)["attempt"]["attempt_id"]
    out = svc.propose_assessment(
        attempt_id, agent_client="agent-a", result="pass", feedback="Clear, correct explanation.",
        criteria=[{"criterion_id": "c1", "passed": True, "rationale": "names atomicity"}],
    )
    grade = out["grade"]
    assert grade["provisional"] is True and grade["correct"] is True
    assert grade["evidence_source"] == "model_judgment"
    assert out["superseded_grade_id"] is not None

    skill_id = svc.get_attempt(attempt_id)["attempt"]["skill_id"]
    masteries = svc.list_evidence(skill_id=skill_id)["masteries"]
    assert all(m["evidence_ids"] == [] for m in masteries)
    assert all(m["policy_state"] != MasteryLabel.INDEPENDENTLY_DEMONSTRATED.value for m in masteries)

    # A second proposal on an already-proposed attempt is allowed (still provisional); a decided grade is not.
    svc.propose_assessment(attempt_id, agent_client="agent-b", result="fail", feedback="Revisited.")


def test_agent_transfer_exercises_never_reach_independent_mastery(svc: ForgeService) -> None:
    skill_id = svc.curriculum.exercises[QUALITATIVE_EXERCISE].skill_id
    assert svc.curriculum.skills[skill_id].is_practical
    for prompt in ("Explain rollback in a payment flow.", "Design a retry-safe transfer.", "Spot the race."):
        exercise = svc.propose_transfer_exercise(skill_id, agent_client="agent-a", prompt=prompt,
                                                 rubric_criteria=["Names the invariant"])
        assert exercise["verification_kind"] == "manual_unverified"
        assert exercise["quarantine_status"] == "unverified:agent:agent-a"
        assert exercise["is_executable"] is False
        attempt = svc.start_attempt(exercise["exercise_version_id"], mode="independent",
                                    self_attestation="independent", agent_client="agent-a")["attempt"]
        svc.submit_attempt(attempt["attempt_id"], submission_content="answer", agent_client="agent-a")
        svc.propose_assessment(attempt["attempt_id"], agent_client="agent-a", result="pass", feedback="good")

    views = [m for m in svc.list_evidence(skill_id=skill_id)["masteries"] if m["skill_id"] == skill_id]
    assert all(v["policy_state"] != MasteryLabel.INDEPENDENTLY_DEMONSTRATED.value for v in views)
    assert all(not v["practical_verified"] for v in views)

    with pytest.raises(NotFoundError):
        svc.propose_transfer_exercise("no-such-skill", agent_client="agent-a", prompt="x")
    with pytest.raises(ValidationError):
        svc.propose_transfer_exercise(skill_id, agent_client="agent-a", prompt="   ")


def test_handoff_bundle_lets_another_agent_resume(svc: ForgeService) -> None:
    session = svc.start_session(agent_client="agent-a")["session"]
    attempt = svc.start_attempt(QUALITATIVE_EXERCISE, session_id=session["session_id"],
                                agent_client="agent-a")["attempt"]
    svc.request_attempt_hint(attempt["attempt_id"], "H1", agent_client="agent-a")
    svc.record_session_context(session["session_id"], "agent-a", "Taught isolation levels; confused by phantoms.")

    bundle = svc.get_session(session["session_id"])
    assert bundle["agent_client"] == "agent-a"
    assert bundle["context_summary"].startswith("Taught isolation levels")
    assert bundle["objectives"] == session["task_plan"]
    assert bundle["assistance_history"][0]["highest_hint_level"] == "H1"

    hint_events = [e for e in svc.list_evidence()["events"] if e["event_type"] == "HintRevealed"]
    assert hint_events[0]["payload"]["agent_client"] == "agent-a"

    with pytest.raises(ValidationError):
        svc.record_session_context(session["session_id"], "agent-b", "x" * 4001)
    svc.advance_session_stage(session["session_id"], "teach", agent_client="agent-b")
    assert svc.get_session(session["session_id"])["agent_client"] == "agent-b"

    svc.advance_session_stage(session["session_id"], "schedule", allow_skip=True, complete=True)
    with pytest.raises(StateTransitionError):
        svc.record_session_context(session["session_id"], "agent-b", "late note")
    with pytest.raises(StateTransitionError):
        svc.advance_session_stage(session["session_id"], "schedule")


def test_migration_backfills_evidence_source(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    with svc.db.connection() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("ALTER TABLE grades DROP COLUMN evidence_source")
        conn.execute("ALTER TABLE sessions DROP COLUMN agent_client")
        conn.execute("ALTER TABLE sessions DROP COLUMN context_summary")
        conn.execute("DELETE FROM schema_migrations WHERE filename = '002_agent_first.sql'")
        grade_sql = (
            "INSERT INTO grades (grade_id, attempt_id, rubric_version, evidence, result, correct, uncertainty, "
            "disagreement_flag, provisional, feedback, observed_facts, created_at) "
            "VALUES (?, ?, 'v1', '[]', ?, 1, 'low', 0, 0, '', ?, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO runs (run_id, attempt_id, runner_identity, fixture_version, suite_version, "
            "verification_kind, outcome, exit_reason, passed_tests, total_tests, stdout_excerpt, stderr_excerpt, "
            "elapsed_ms, created_at) VALUES ('run-1', 'att-run', 'python', 'f', 's', 'verified_execution', "
            "'passed', 'ok', 1, 1, '', '', 0, '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(grade_sql, ("g-run", "att-run", "pass", "[]"))
        conn.execute(grade_sql, ("g-manual", "att-x", "pass", '["regrade_reason=manual_regrade"]'))
        conn.execute(grade_sql, ("g-model", "att-y", "pending", "[]"))

    svc.db.migrate()
    with svc.db.connection() as conn:
        sources = dict(conn.execute("SELECT grade_id, evidence_source FROM grades").fetchall())
        conn.execute("SELECT agent_client, context_summary FROM sessions").fetchall()
    assert sources == {
        "g-run": "verified_execution",
        "g-manual": "learner_self_attestation",
        "g-model": "model_judgment",
    }


def test_migration_003_drops_provider_telemetry_and_keeps_data(tmp_path: Path) -> None:
    import sqlite3

    home = tmp_path / "home"
    home.mkdir(parents=True)
    db_path = home / "forge.db"
    migrations_dir = Path(__file__).resolve().parents[2] / "services/core/forge_core/storage/migrations"

    # Build a fresh database using only migrations 001 + 002 (pre-003 schema).
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("CREATE TABLE schema_migrations (filename TEXT PRIMARY KEY)")
        for fname in ("001_initial.sql", "002_agent_first.sql"):
            conn.executescript((migrations_dir / fname).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (filename) VALUES (?)", (fname,))
        now = "2026-01-15T12:00:00+00:00"
        conn.execute(
            "INSERT INTO learners (learner_id, locale, explanation_locale, timezone, goals, preferences, created_at) "
            "VALUES ('learner-default', 'en', 'en', 'America/Chicago', '[]', '{}', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO skills (skill_id, pack_id, title, description, track, current_version, is_practical) "
            "VALUES ('backend.transactions.isolation', '02_backend_supabase', 'Transactions', 'Isolation', 'backend', 1, 1)"
        )
        conn.execute(
            "INSERT INTO skill_versions (skill_version_id, skill_id, version, objectives, prerequisite_ids, "
            "sources, misconceptions, content_hash) "
            "VALUES ('backend.transactions.isolation@1', 'backend.transactions.isolation', 1, '[]', '[]', '[]', '[]', 'h1')"
        )
        conn.execute(
            "INSERT INTO exercise_versions (exercise_version_id, exercise_id, skill_id, skill_version, version, kind, "
            "difficulty, expected_minutes, runner, verification_kind, prompt, hints, rubric, fixture_hash, test_hash, "
            "rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall) "
            "VALUES ('backend-recall-transactions@1', 'backend-recall-transactions', 'backend.transactions.isolation', "
            "1, 1, 'recall', 1, 5, 'manual', 'rubric_only', 'Explain ACID.', '{}', '{}', 'f', 't', 'r', 'approved', "
            "0, 0, 1)"
        )
        conn.execute(
            "INSERT INTO sessions (session_id, learner_id, budget_minutes, stage, state, task_plan, started_at, "
            "updated_at, agent_client, context_summary) "
            "VALUES ('sess-1', 'learner-default', 30, 'practice', 'active', '[]', ?, ?, 'codex', 'Handoff note.')",
            (now, now),
        )
        conn.execute(
            "INSERT INTO attempts (attempt_id, session_id, learner_id, exercise_version_id, skill_id, mode, "
            "is_assisted, highest_hint_level, hint_history, solution_revealed, state, draft_content, "
            "submission_content, submission_hash, self_attestation, docs_policy, assessment_kind, created_at, "
            "submitted_at, updated_at, submission_locked) "
            "VALUES ('att-1', 'sess-1', 'learner-default', 'backend-recall-transactions@1', "
            "'backend.transactions.isolation', 'practice', 0, 'H0', '[]', 0, 'graded', '', 'Atomicity.', 'hash-1', "
            "'independent', 'none', 'practice', ?, ?, ?, 1)",
            (now, now, now),
        )
        conn.execute(
            "INSERT INTO grades (grade_id, attempt_id, rubric_version, evidence, result, correct, uncertainty, "
            "disagreement_flag, provisional, feedback, observed_facts, created_at, evidence_source) "
            "VALUES ('grade-1', 'att-1', 'r1', '[]', 'pending', NULL, 'high', 0, 1, 'Awaiting proposal.', '[]', ?, "
            "'model_judgment')",
            (now,),
        )
        conn.execute(
            "INSERT INTO learning_events (event_id, learner_id, event_type, payload, schema_version, occurred_at, "
            "idempotency_key) VALUES ('ev-1', 'learner-default', 'AttemptSubmitted', '{\"attempt_id\":\"att-1\"}', "
            "1, ?, 'idem-1')",
            (now,),
        )
        conn.execute(
            "INSERT INTO model_calls (call_id, learner_id, role, provider, model, duration_ms, status, created_at) "
            "VALUES ('call-1', 'learner-default', 'tutor', 'fake', 'fake-v1', 5, 'ok', ?)",
            (now,),
        )
        conn.commit()
        pre_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        pre_indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert "model_calls" in pre_tables
        assert "model_calls_learner_id_idx" in pre_indexes

    # Opening ForgeService runs migration 003 against the 001+002 database.
    svc = ForgeService(forge_home=home)
    with svc.db.connection() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        applied = {row[0] for row in conn.execute("SELECT filename FROM schema_migrations")}
        events_count = conn.execute("SELECT COUNT(*) FROM learning_events WHERE event_id = 'ev-1'").fetchone()[0]
    assert "model_calls" not in tables
    assert not any(idx.startswith("model_calls_") for idx in indexes)
    assert {"001_initial.sql", "002_agent_first.sql", "003_drop_model_calls.sql"} <= applied
    assert events_count == 1
    assert svc.get_session("sess-1")["context_summary"] == "Handoff note."
    assert svc.get_attempt("att-1")["grades"][-1]["result"] == "pending"


def test_cli_tool_command_is_a_peer_adapter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from forge_core.cli.main import main as cli_main

    home = ["--home", str(tmp_path / "home")]
    assert cli_main([*home, "tool"]) == 0
    assert "forge_propose_assessment" in json.loads(capsys.readouterr().out)

    assert cli_main([*home, "tool", "forge_start_session", "agent_client=codex", "budget_minutes=20"]) == 0
    session = json.loads(capsys.readouterr().out)["session"]
    assert session["agent_client"] == "codex" and session["budget_minutes"] == 20

    assert cli_main([*home, "tool", "forge_start_session", "agent_client=Bad Slug"]) == 2
    assert cli_main([*home, "tool", "forge_get_session", "session_id=sess-missing"]) == 1
    assert cli_main([*home, "tool", "forge_nope"]) == 2
