"""Tests for empty-by-default installs, agent-authored curriculum, purge-preloaded migration, read feeds, and review fixes."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from forge_core.api.app import create_app
from forge_core.cli.main import main as cli_main
from forge_core.domain.events import EventType
from forge_core.domain.models import (
    AssistanceMode,
    ExerciseKind,
    ExerciseVersion,
    HintLevel,
    MasteryLabel,
    Run,
    RunOutcome,
    SelfAttestation,
    VerificationKind,
)
from forge_core.errors import (
    NotFoundError,
    QuarantineError,
    StateTransitionError,
    ValidationError,
)
from forge_core.runner.isolation import check_isolation
from forge_core.services import ForgeService


def _passing_run(ws: object, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
    # An unsolved starter must fail (quarantine requires a negative case); anything else passes.
    unsolved = bool(ex.starter_files) and (ws == dict(ex.starter_files) or any("return None" in t for t in ws.values()))  # type: ignore[attr-defined]
    return Run(
        run_id=f"run-{attempt_id}",
        attempt_id=attempt_id,
        runner_identity="fake-runner",
        fixture_version=ex.fixture_hash,
        suite_version=ex.test_hash,
        verification_kind=ex.verification_kind,
        simulation_label=ex.simulation_label,
        outcome=RunOutcome.FAILED_ASSERTIONS if unsolved else RunOutcome.PASSED,
        exit_reason="All tests passed",
        passed_tests=2,
        total_tests=2,
        stdout_excerpt="",
        stderr_excerpt="",
        elapsed_ms=10,
        created_at="2026-06-01T12:00:00+00:00",
    )


def _seed_legacy_pack_db(svc: ForgeService, tmp_path: Path) -> dict[str, Any]:
    """Seed a DB with preloaded legacy_pack rows, partial learner history, and agent-authored rows."""
    svc.init_workspace()
    learner = svc.ensure_learner()
    now = "2026-06-01T12:00:00+00:00"

    # Seed 5 preloaded legacy_pack skills, 6 legacy exercises, and 2 pack_doc sources directly in SQLite.
    with svc.db.transaction() as conn:
        legacy_skills = [
            ("legacy.attempt.skill", "01_fundamentals", "Attempted Legacy Skill"),
            ("legacy.review.skill", "02_backend", "Reviewed Legacy Skill"),
            ("legacy.project.skill", "03_aws", "Project-Mapped Legacy Skill"),
            ("legacy.untouched.a", "04_rust", "Untouched Legacy A"),
            ("legacy.untouched.b", "04_rust", "Untouched Legacy B"),
        ]
        for sid, pack_id, title in legacy_skills:
            conn.execute(
                """INSERT INTO skills (skill_id, pack_id, title, description, track, current_version, is_practical, origin)
                   VALUES (?, ?, ?, ?, ?, 1, 1, 'legacy_pack')""",
                (sid, pack_id, title, f"Desc for {sid}", pack_id),
            )
            sources_json = json.dumps(
                ["src-legacy-orphan"] if sid.startswith("legacy.untouched.") else ["src-legacy-kept"]
            )
            conn.execute(
                """INSERT INTO skill_versions (skill_version_id, skill_id, version, objectives, prerequisite_ids,
                       sources, misconceptions, content_hash)
                   VALUES (?, ?, 1, '["conceptual"]', '[]', ?, '[]', ?)""",
                (f"{sid}@1", sid, sources_json, f"hash-{sid}"),
            )

        conn.execute(
            "INSERT INTO skill_prerequisites (skill_id, prerequisite_id) VALUES ('legacy.untouched.b', 'legacy.untouched.a')"
        )

        legacy_exercises = [
            ("legacy-ex-attempted@1", "legacy-ex-attempted", "legacy.attempt.skill"),
            ("legacy-ex-untouched-on-kept@1", "legacy-ex-untouched-on-kept", "legacy.attempt.skill"),
            ("legacy-ex-review@1", "legacy-ex-review", "legacy.review.skill"),
            ("legacy-ex-project@1", "legacy-ex-project", "legacy.project.skill"),
            ("legacy-ex-untouched-a@1", "legacy-ex-untouched-a", "legacy.untouched.a"),
            ("legacy-ex-untouched-b@1", "legacy-ex-untouched-b", "legacy.untouched.b"),
        ]
        for evid, exid, sid in legacy_exercises:
            conn.execute(
                """INSERT INTO exercise_versions (
                       exercise_version_id, exercise_id, skill_id, skill_version, version, kind, difficulty,
                       expected_minutes, runner, verification_kind, prompt, hints, rubric, fixture_hash,
                       test_hash, rubric_hash, quarantine_status, is_diagnostic, is_transfer, is_recall, origin
                   ) VALUES (?, ?, ?, 1, 1, 'recall', 2, 10, 'manual', 'rubric_only', 'Prompt', '{}', '{}',
                             'f', 't', 'r', 'validated', 0, 0, 1, 'legacy_pack')""",
                (evid, exid, sid),
            )

        for src_id in ("src-legacy-kept", "src-legacy-orphan"):
            conn.execute(
                """INSERT INTO sources (source_id, origin, source_kind, title, version_or_commit, span,
                       content_hash, retrieval_status, retrieved_at, content, learner_id, project_id)
                   VALUES (?, ?, 'pack_doc', ?, '1', 'full', ?, 'cached', ?, 'Legacy doc text', NULL, NULL)""",
                (src_id, src_id, src_id, f"h-{src_id}", now),
            )

        # History 1: attempt + grade + event on legacy.attempt.skill / legacy-ex-attempted@1
        conn.execute(
            """INSERT INTO attempts (attempt_id, session_id, learner_id, exercise_version_id, skill_id, mode,
                   is_assisted, highest_hint_level, hint_history, solution_revealed, state, draft_content,
                   submission_content, submission_hash, self_attestation, docs_policy, assessment_kind,
                   created_at, submitted_at, updated_at, submission_locked)
               VALUES ('att-legacy-1', NULL, ?, 'legacy-ex-attempted@1', 'legacy.attempt.skill', 'independent',
                       0, 'H0', '[]', 0, 'graded', '', 'answer', 'h-sub', 'independent', 'none', 'practice',
                       ?, ?, ?, 1)""",
            (learner.learner_id, now, now, now),
        )
        conn.execute(
            """INSERT INTO grades (grade_id, attempt_id, rubric_version, evidence, result, correct, uncertainty,
                   disagreement_flag, provisional, feedback, observed_facts, created_at, evidence_source)
               VALUES ('grade-legacy-1', 'att-legacy-1', '1', '[]', 'pass', 1, 'low', 0, 0, 'ok', '[]', ?, 'rubric_only')""",
            (now,),
        )
        conn.execute(
            """INSERT INTO learning_events (event_id, learner_id, event_type, payload, schema_version, occurred_at, idempotency_key)
               VALUES ('evt-legacy-1', ?, 'AttemptSubmitted', ?, 1, ?, 'idem-legacy-1')""",
            (
                learner.learner_id,
                json.dumps({"attempt_id": "att-legacy-1", "skill_id": "legacy.attempt.skill", "exercise_version_id": "legacy-ex-attempted@1"}),
                now,
            ),
        )

        # History 2: scheduled review on legacy.review.skill
        conn.execute(
            """INSERT INTO reviews (review_id, learner_id, skill_id, due_local_date, due_utc, timezone,
                   interval_index, state, updated_at)
               VALUES ('rev-legacy-1', ?, 'legacy.review.skill', '2026-06-05', ?, 'America/Chicago', 0, 'scheduled', ?)""",
            (learner.learner_id, now, now),
        )

        # History 3: project_skills mapping on legacy.project.skill
        conn.execute(
            "INSERT INTO projects (project_id, root_alias, root_path, created_at) VALUES ('proj-leg', 'leg', ?, ?)",
            (str(tmp_path), now),
        )
        conn.execute(
            """INSERT INTO snapshots (snapshot_id, project_id, root_alias, commit_sha, dirty_hash,
                   inventory_version, import_scope, file_count, excluded_count, created_at)
               VALUES ('snap-leg', 'proj-leg', 'leg', 'abc123', 'dirty', 1, '{}', 1, 0, ?)""",
            (now,),
        )
        conn.execute(
            """INSERT INTO project_skills (project_skill_id, snapshot_id, skill_id, source_spans, relevance, hypothesis, approval_status)
               VALUES ('ps-leg-1', 'snap-leg', 'legacy.project.skill', '[]', 0.9, 'hyp', 'approved')"""
        )

    # Also author one brand-new agent skill + exercise to prove agent content is never purged.
    svc.upsert_skill(
        agent_client="claude-code",
        skill_id="agent.go.context",
        title="Go Context Cancellation",
        description="Propagate deadlines and cancellation with context.Context.",
        track="go",
    )
    svc.create_exercise(
        agent_client="claude-code",
        skill_id="agent.go.context",
        exercise_id="go-ctx-recall",
        kind="recall",
        prompt="Why should context.Context be the first parameter?",
    )
    return {
        "expected_delete_skills": ["legacy.untouched.a", "legacy.untouched.b"],
        "expected_kept_skills": ["legacy.attempt.skill", "legacy.project.skill", "legacy.review.skill"],
        "expected_delete_exercises": [
            "legacy-ex-project@1",
            "legacy-ex-review@1",
            "legacy-ex-untouched-a@1",
            "legacy-ex-untouched-b@1",
            "legacy-ex-untouched-on-kept@1",
        ],
        "expected_kept_exercises": ["legacy-ex-attempted@1"],
    }


# ---------------------------------------------------------------------------
# 1. Empty fresh install & honest unassessed reporting (Req 1 & 11)
# ---------------------------------------------------------------------------


def test_fresh_install_starts_empty_and_never_invents_progress(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    init = svc.init_workspace()
    assert init["skills_count"] == 0
    assert init["exercises_count"] == 0
    assert init["sources_count"] == 0

    mission = svc.get_mission(minutes=30)
    assert mission["recommended_next"] is None
    assert mission["plan"]["tasks"] == []
    assert mission["due_reviews"] == []
    assert mission["skills_needing_practice"] == []
    assert mission["learning_progress"]["total_skills"] == 0
    assert mission["learning_progress"]["unassessed_skills"] == 0
    assert mission["learning_progress"]["fraction"] is None
    assert mission["project_completion"]["fraction"] is None

    progress = svc.list_skills()
    assert progress["skills"] == []
    assert progress["edges"] == []
    assert progress["tracks"] == []
    assert svc.list_due_reviews()["due"] == []
    assert svc.list_interview_scenarios() == []
    assert svc.list_activity()["items"] == []
    assert svc.list_sessions()["sessions"] == []
    assert svc.get_agent_status() == {"agent_client": None, "last_activity_at": None, "active": False}

    # Authoring a skill with no evidence must report unassessed and p=None (never 0%).
    svc.upsert_skill(
        agent_client="claude-code",
        skill_id="go.errors.wrapping",
        title="Go Error Wrapping",
        description="Use fmt.Errorf with %w and errors.Is/As.",
        track="go",
    )
    listed = svc.list_skills()["skills"][0]
    assert listed["display_label"] == MasteryLabel.UNASSESSED.value
    assert listed["policy_state"] == MasteryLabel.UNASSESSED.value
    assert listed["p"] is None
    assert listed["evidence_count"] == 0

    detail = svc.get_skill_detail("go.errors.wrapping")
    assert detail["display_label"] == MasteryLabel.UNASSESSED.value
    assert detail["p"] is None

    mission2 = svc.get_mission()
    assert mission2["skills_needing_practice"][0]["p"] is None
    assert mission2["skills_needing_practice"][0]["display_label"] == MasteryLabel.UNASSESSED.value


# ---------------------------------------------------------------------------
# 2. Agent authoring: skills, prerequisites, exercises, objectives (Req 2)
# ---------------------------------------------------------------------------


def test_skill_versioning_and_prerequisite_dag_validation(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    s1 = svc.upsert_skill(
        agent_client="claude-code",
        skill_id="go.slices.basics",
        title="Go Slices",
        description="Slice headers, length, capacity, and append.",
        track="go",
        difficulty=2,
    )
    assert s1["created"] is True
    assert s1["skill"]["origin"] == "agent"
    assert s1["skill"]["author"] == "claude-code"
    assert s1["skill"]["current_version"] == 1

    # Idempotent repeat does not bump version.
    s1_again = svc.upsert_skill(
        agent_client="claude-code",
        skill_id="go.slices.basics",
        title="Go Slices",
        description="Slice headers, length, capacity, and append.",
        track="go",
        difficulty=2,
    )
    assert s1_again["version_bumped"] is False
    assert s1_again["skill"]["current_version"] == 1

    # Update bumps version and preserves v1 history row.
    s1_v2 = svc.upsert_skill(
        agent_client="codex",
        skill_id="go.slices.basics",
        title="Go Slices & Backing Arrays",
        description="Slice headers, aliasing, capacity growth.",
        track="go",
        difficulty=3,
    )
    assert s1_v2["version_bumped"] is True
    assert s1_v2["skill"]["current_version"] == 2
    assert s1_v2["skill"]["author"] == "codex"
    with svc.db.connection() as conn:
        versions = [r[0] for r in conn.execute("SELECT version FROM skill_versions WHERE skill_id = 'go.slices.basics' ORDER BY version")]
    assert versions == [1, 2]

    # Prerequisite DAG: chain s1 -> s2 -> s3, reject self-edge, unknown skill, and cycles.
    svc.upsert_skill(agent_client="codex", skill_id="go.maps.basics", title="Go Maps", description="Map semantics.", track="go")
    svc.upsert_skill(agent_client="codex", skill_id="go.concurrency.mutex", title="Go Mutexes", description="Sync mutex.", track="go")

    added = svc.add_prerequisite(agent_client="codex", skill_id="go.maps.basics", prerequisite_id="go.slices.basics")
    assert added["added"] is True
    assert added["prerequisite_ids"] == ["go.slices.basics"]

    # Idempotent re-add
    added_again = svc.add_prerequisite(agent_client="codex", skill_id="go.maps.basics", prerequisite_id="go.slices.basics")
    assert added_again["added"] is False

    svc.add_prerequisite(agent_client="codex", skill_id="go.concurrency.mutex", prerequisite_id="go.maps.basics")

    # Reject self-edge
    with pytest.raises(ValidationError, match="cannot depend on itself"):
        svc.add_prerequisite(agent_client="codex", skill_id="go.slices.basics", prerequisite_id="go.slices.basics")

    # Reject unknown skill
    with pytest.raises(NotFoundError):
        svc.add_prerequisite(agent_client="codex", skill_id="go.slices.basics", prerequisite_id="go.does.not.exist")

    # Reject 3-node cycle: go.slices.basics -> go.concurrency.mutex
    with pytest.raises(ValidationError, match="cycle"):
        svc.add_prerequisite(agent_client="codex", skill_id="go.slices.basics", prerequisite_id="go.concurrency.mutex")

    # Remove prerequisite cleanly and verify idempotency.
    removed = svc.remove_prerequisite(agent_client="codex", skill_id="go.concurrency.mutex", prerequisite_id="go.maps.basics")
    assert removed["removed"] is True
    assert removed["prerequisite_ids"] == []
    removed_again = svc.remove_prerequisite(agent_client="codex", skill_id="go.concurrency.mutex", prerequisite_id="go.maps.basics")
    assert removed_again["removed"] is False


def test_exercise_immutability_superseding_versions_and_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(
        agent_client="claude-code",
        skill_id="py.algos.twosum",
        title="Two Sum",
        description="Linear-time pair search.",
        track="python",
    )

    monkeypatch.setattr(svc.controller, "prepare", lambda _ex, files, **_kw: dict(files))
    monkeypatch.setattr(svc.controller, "run", _passing_run)

    # Reject string test file path references on agent-authored exercises.
    with pytest.raises(ValidationError, match="inline test object"):
        svc.create_exercise(
            agent_client="claude-code",
            skill_id="py.algos.twosum",
            exercise_id="two-sum",
            kind="implementation",
            prompt="Implement solve.",
            runner="python",
            starter_files={"solution.py": "def solve(x): return []\n"},
            public_tests=["/etc/passwd"],  # type: ignore[list-item]
            reference_solution={"solution.py": "def solve(x): return [0, 1]\n"},
        )

    # Reject missing reference_solution on executable exercise.
    with pytest.raises(QuarantineError):
        svc.create_exercise(
            agent_client="claude-code",
            skill_id="py.algos.twosum",
            exercise_id="two-sum",
            kind="implementation",
            prompt="Implement solve.",
            runner="python",
            starter_files={"solution.py": "def solve(x): return []\n"},
            public_tests=[{"id": "p1", "input_json": {"nums": [2, 7], "target": 9}, "expected_json": [0, 1]}],
        )

    v1 = svc.create_exercise(
        agent_client="claude-code",
        skill_id="py.algos.twosum",
        exercise_id="two-sum",
        kind="implementation",
        prompt="Return indices summing to target.",
        runner="python",
        starter_files={"solution.py": "def solve(data):\n    return []\n"},
        public_tests=[{"id": "p1", "input_json": {"nums": [2, 7], "target": 9}, "expected_json": [0, 1]}],
        hidden_tests=[{"id": "h1", "input_json": {"nums": [3, 2, 4], "target": 6}, "expected_json": [1, 2]}],
        reference_solution={"solution.py": "def solve(data):\n    return [0, 1]\n"},
        hints={"H1": "Use a hash map.", "H4": "Store complement -> index."},
    )
    assert v1["exercise_version_id"] == "two-sum@1"
    assert v1["origin"] == "agent"
    assert v1["author"] == "claude-code"
    assert v1["verification_kind"] == "verified_execution"
    assert v1["protected_tests_count"] == 1
    assert "protected_tests" not in v1
    assert "reference_solution" not in v1
    assert "hints" not in v1

    # Start an attempt against v1 -> v1 is now frozen at the DB boundary too.
    att = svc.start_attempt("two-sum@1", mode="independent", self_attestation="independent", agent_client="claude-code")["attempt"]
    stored_v1 = svc._resolve_exercise("two-sum@1")
    with pytest.raises(StateTransitionError, match="already has attempts"):
        svc.repo.upsert(stored_v1.model_copy(update={"test_hash": "tampered-hash"}))

    # Updating the exercise via create_exercise creates a superseding v2 without mutating v1!
    v2 = svc.create_exercise(
        agent_client="codex",
        skill_id="py.algos.twosum",
        exercise_id="two-sum",
        kind="implementation",
        prompt="Return indices summing to target (v2 with negative numbers).",
        runner="python",
        starter_files={"solution.py": "def solve(data):\n    return []\n"},
        public_tests=[{"id": "p1", "input_json": {"nums": [2, 7], "target": 9}, "expected_json": [0, 1]}],
        hidden_tests=[{"id": "h2", "input_json": {"nums": [-3, 4, 3], "target": 0}, "expected_json": [0, 2]}],
        reference_solution={"solution.py": "def solve(data):\n    return [0, 2]\n"},
    )
    assert v2["exercise_version_id"] == "two-sum@2"
    assert v2["superseded_version_id"] == "two-sum@1"
    assert v2["test_hash"] != v1["test_hash"]
    assert svc._resolve_exercise("two-sum@1").test_hash == v1["test_hash"]
    # Existing attempt still resolves v1 cleanly.
    assert svc.get_attempt(att["attempt_id"])["exercise"]["exercise_version_id"] == "two-sum@1"
    # Skill detail lists the active latest version (v2).
    skill_exs = svc.get_skill_detail("py.algos.twosum")["exercises"]
    assert [e["exercise_version_id"] for e in skill_exs] == ["two-sum@2"]


def test_learning_objectives_on_learner_and_session(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="claude-code", skill_id="k8s.pods", title="Pods", description="Pod lifecycle.", track="kubernetes")
    svc.upsert_skill(agent_client="claude-code", skill_id="k8s.services", title="Services", description="ClusterIP routing.", track="kubernetes")

    res_learner = svc.set_learning_objectives(
        agent_client="claude-code",
        objectives=[{"goal": "Deploy a web service on Kubernetes", "skill_ids": ["k8s.pods", "k8s.services"]}],
    )
    assert res_learner["scope"] == "learner"
    assert svc.get_mission()["learning_objectives"][0]["skill_ids"] == ["k8s.pods", "k8s.services"]

    sess = svc.start_session(agent_client="claude-code")["session"]
    res_sess = svc.set_learning_objectives(
        agent_client="claude-code",
        session_id=sess["session_id"],
        objectives=[{"goal": "Debug pod crashloops", "skill_ids": ["k8s.pods"]}],
    )
    assert res_sess["scope"] == "session"
    assert svc.get_session(sess["session_id"])["learning_objectives"][0]["goal"] == "Debug pod crashloops"

    with pytest.raises(NotFoundError):
        svc.set_learning_objectives(
            agent_client="claude-code",
            objectives=[{"goal": "Unknown", "skill_ids": ["no.such.skill"]}],
        )


# ---------------------------------------------------------------------------
# 3. Requirement 5: 3-skill prereq chain + isolated Docker execution -> BKT + review + mission
# ---------------------------------------------------------------------------


@pytest.mark.docker
def test_agent_authored_3_skill_chain_in_real_docker_isolation(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    iso = check_isolation(svc.config.runner)
    if not (iso.available and iso.images_ready.get(svc.config.runner.polyglot_image)):
        pytest.skip("BLOCKED: Docker isolation or polyglot image unavailable.")

    # Agent authors 3 skills with prerequisite chain: s1 -> s2 -> s3
    svc.upsert_skill(agent_client="claude-code", skill_id="net.http.parse", title="HTTP Request Parsing", description="Parse status lines.", track="networking")
    svc.upsert_skill(agent_client="claude-code", skill_id="net.http.routing", title="HTTP Routing", description="Route paths and params.", track="networking")
    svc.upsert_skill(agent_client="claude-code", skill_id="net.http.middleware", title="HTTP Middleware", description="Chain handlers cleanly.", track="networking")
    svc.add_prerequisite(agent_client="claude-code", skill_id="net.http.routing", prerequisite_id="net.http.parse")
    svc.add_prerequisite(agent_client="claude-code", skill_id="net.http.middleware", prerequisite_id="net.http.routing")

    solution_code = (
        "def solve(data):\n"
        "    parts = data['line'].strip().split(' ')\n"
        "    return {'method': parts[0], 'path': parts[1], 'version': parts[2]}\n"
    )
    bad_code = "def solve(data):\n    return {'method': 'BAD'}\n"

    ex1 = svc.create_exercise(
        agent_client="claude-code",
        skill_id="net.http.parse",
        exercise_id="http-parse-line",
        kind="implementation",
        prompt="Parse an HTTP request line into method, path, and version.",
        runner="python",
        starter_files={"solution.py": "def solve(data):\n    return {}\n"},
        public_tests=[
            {
                "id": "get-root",
                "input_json": {"line": "GET /health HTTP/1.1"},
                "expected_json": {"method": "GET", "path": "/health", "version": "HTTP/1.1"},
            }
        ],
        hidden_tests=[
            {
                "id": "post-api",
                "input_json": {"line": "POST /api/v1/items HTTP/1.1"},
                "expected_json": {"method": "POST", "path": "/api/v1/items", "version": "HTTP/1.1"},
            }
        ],
        reference_solution={"solution.py": solution_code},
        negative_solution={"solution.py": bad_code},
        hints={"H1": "Split on spaces.", "H4": solution_code},
    )
    assert "reference_solution_passed" in ex1["quarantine_checks"]
    assert "negative_solution_rejected" in ex1["quarantine_checks"]

    # Add a diagnostic exercise on s2 and s3 so mission recommends s1 first (and s2 diagnostic is also visible).
    svc.create_exercise(
        agent_client="claude-code",
        skill_id="net.http.routing",
        exercise_id="http-routing-diag",
        kind="diagnostic",
        prompt="How does path parameter matching prioritize static vs dynamic segments?",
    )
    svc.create_exercise(
        agent_client="claude-code",
        skill_id="net.http.middleware",
        exercise_id="http-mw-impl",
        kind="implementation",
        prompt="Implement middleware ordering.",
    )

    # Before completing s1, mission recommends s1 (not blocked s3).
    mission_before = svc.get_mission(minutes=60)
    planned_skills_before = [t["skill_id"] for t in mission_before["plan"]["tasks"]]
    assert "net.http.parse" in planned_skills_before
    assert "net.http.middleware" not in planned_skills_before

    # Learner completes s1 independently in verified Docker isolation.
    sess = svc.start_session(topic="net.http.parse", agent_client="claude-code")["session"]
    att = svc.start_attempt(
        "http-parse-line@1",
        mode=AssistanceMode.INDEPENDENT,
        session_id=sess["session_id"],
        self_attestation=SelfAttestation.INDEPENDENT,
        agent_client="claude-code",
    )["attempt"]
    sub = svc.submit_attempt(att["attempt_id"], submission_content=solution_code, agent_client="claude-code")

    assert sub["run"]["outcome"] == "passed"
    assert sub["run"]["verification_kind"] == "verified_execution"
    assert sub["run"]["test_author"] == "claude-code"
    assert sub["grade"]["result"] == "pass"
    assert sub["grade"]["evidence_source"] == "verified_execution"
    assert sub["grade"]["provisional"] is False
    assert any("test_author=claude-code" in fact for fact in sub["grade"]["observed_facts"])

    # Mastery moved (default BKT p0=0.25 -> 0.648) and review got scheduled!
    detail = svc.get_skill_detail("net.http.parse")
    assert detail["p"] == pytest.approx(0.648, abs=1e-6)
    assert detail["next_review_date"] is not None
    due_info = svc.list_due_reviews()
    assert len(due_info["due"]) + len(due_info["upcoming"]) == 1

    # Mission recommends next skill (s2 diagnostic ranks above already-passed s1 because s1 has Repeated exercise penalty + higher p).
    mission_after = svc.get_mission(minutes=60)
    assert mission_after["recommended_next"]["skill_id"] == "net.http.routing"

    # Portfolio export shows verified_execution with test_author attached!
    portfolio = svc.export_portfolio()
    assert len(portfolio["verified_execution"]) == 1
    assert portfolio["verified_execution"][0]["test_author"] == "claude-code"
    assert "[test author: claude-code]" in portfolio["markdown"]


# ---------------------------------------------------------------------------
# 4. Safe migration: forge content purge-preloaded (Req 3)
# ---------------------------------------------------------------------------


def test_purge_preloaded_dry_run_apply_backup_and_idempotency(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "forge_home"
    svc = ForgeService(forge_home=home)
    expected = _seed_legacy_pack_db(svc, tmp_path)

    # 1. Default CLI (dry-run) prints counts and mutates nothing.
    assert cli_main(["--home", str(home), "content", "purge-preloaded", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True
    assert dry["backup_path"] is None
    assert dry["would_delete"] == {"skills": 2, "exercises": 5, "sources": 1}
    assert dry["kept_legacy_pack"] == {"skills": 3, "exercises": 1}
    assert dry["delete_skill_ids"] == expected["expected_delete_skills"]
    assert dry["kept_skill_ids"] == expected["expected_kept_skills"]
    assert dry["delete_exercise_version_ids"] == expected["expected_delete_exercises"]
    assert dry["kept_exercise_version_ids"] == expected["expected_kept_exercises"]

    # Confirm DB untouched by dry-run.
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0] == 6

    # 2. Apply with --yes: writes backup first, deletes untouched legacy rows, keeps history & agent rows.
    assert cli_main(["--home", str(home), "content", "purge-preloaded", "--yes", "--json"]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["dry_run"] is False
    assert applied["backup_path"] is not None
    assert Path(applied["backup_path"]).is_file()
    assert applied["deleted"] == {"skills": 2, "exercises": 5, "sources": 1}
    assert applied["kept_legacy_pack"] == {"skills": 3, "exercises": 1}

    with svc.db.connection() as conn:
        remaining_skills = {r["skill_id"]: r["origin"] for r in conn.execute("SELECT skill_id, origin FROM skills")}
        remaining_exs = {
            r["exercise_version_id"]: r["origin"]
            for r in conn.execute("SELECT exercise_version_id, origin FROM exercise_versions")
        }
        assert remaining_skills == {
            "legacy.attempt.skill": "legacy_pack",
            "legacy.review.skill": "legacy_pack",
            "legacy.project.skill": "legacy_pack",
            "agent.go.context": "agent",
        }
        assert remaining_exs == {
            "legacy-ex-attempted@1": "legacy_pack",
            "go-ctx-recall@1": "agent",
        }
        # Genuine learner history is preserved 100%.
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE attempt_id = 'att-legacy-1'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM grades WHERE grade_id = 'grade-legacy-1'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM reviews WHERE review_id = 'rev-legacy-1'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM project_skills WHERE project_skill_id = 'ps-leg-1'").fetchone()[0] == 1
        assert [
            r[0] for r in conn.execute("SELECT source_id FROM sources WHERE source_kind = 'pack_doc'").fetchall()
        ] == ["src-legacy-kept"]

    # Backup still has all 6 original skills.
    with sqlite3.connect(applied["backup_path"]) as bkp_conn:
        assert bkp_conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0] == 6

    # 3. Idempotent second run deletes 0 rows and keeps the same legacy items.
    assert cli_main(["--home", str(home), "content", "purge-preloaded", "--yes", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["deleted"] == {"skills": 0, "exercises": 0, "sources": 0}
    assert second["kept_legacy_pack"] == {"skills": 3, "exercises": 1}


# ---------------------------------------------------------------------------
# 5. Dashboard read endpoints: /activity, /sessions, /agent/status (Req 8-10)
# ---------------------------------------------------------------------------


def test_dashboard_read_endpoints_activity_sessions_agent_status(tmp_path: Path) -> None:
    svc = ForgeService(forge_home=tmp_path / "home")
    app = create_app(svc)
    client = TestClient(app)

    svc.upsert_skill(agent_client="claude-code", skill_id="sql.joins", title="SQL Joins", description="Inner/left joins.", track="sql")
    svc.create_exercise(agent_client="claude-code", skill_id="sql.joins", exercise_id="sql-joins-1", kind="recall", prompt="Explain LEFT JOIN.")
    s1 = svc.start_session(budget_minutes=20, agent_client="claude-code")["session"]
    att = svc.start_attempt("sql-joins-1@1", session_id=s1["session_id"], agent_client="claude-code")["attempt"]
    svc.submit_attempt(att["attempt_id"], submission_content="Keeps unmatched left rows.", agent_client="claude-code")
    svc.record_session_context(s1["session_id"], "claude-code", "Covered LEFT JOIN basics.")
    svc.advance_session_stage(s1["session_id"], "schedule", allow_skip=True, complete=True, agent_client="claude-code")

    s2 = svc.start_session(budget_minutes=30, agent_client="codex")["session"]
    svc.record_session_context(s2["session_id"], "codex", "Started follow-up session.")

    # Paged /activity newest first
    page1 = client.get("/api/v1/activity?limit=2").json()
    assert len(page1["items"]) == 2
    assert page1["has_more"] is True
    assert page1["next_before"] is not None
    assert page1["items"][0]["sequence"] > page1["items"][1]["sequence"]
    for item in page1["items"]:
        assert {"type", "skill", "session", "agent_client", "evidence_source", "timestamp", "summary"}.issubset(item.keys())

    page2 = client.get(f"/api/v1/activity?limit=2&before={page1['next_before']}").json()
    assert len(page2["items"]) == 2
    assert page2["items"][0]["sequence"] < page1["items"][-1]["sequence"]

    # Filter by skill_id and since
    since_items = client.get(f"/api/v1/activity?since={page2['items'][0]['sequence']}").json()["items"]
    assert all(i["sequence"] > page2["items"][0]["sequence"] for i in since_items)
    skill_items = client.get("/api/v1/activity?skill_id=sql.joins").json()["items"]
    assert skill_items and all(i["skill"] == "sql.joins" for i in skill_items)

    # Paged /sessions newest first
    sess_p1 = client.get("/api/v1/sessions?limit=1").json()
    assert len(sess_p1["sessions"]) == 1
    assert sess_p1["has_more"] is True
    assert sess_p1["sessions"][0]["id"] == s2["session_id"]
    assert sess_p1["sessions"][0]["agent_client"] == "codex"
    assert sess_p1["sessions"][0]["context_summary"] == "Started follow-up session."

    sess_p2 = client.get(f"/api/v1/sessions?limit=1&before={sess_p1['next_before']}").json()
    assert len(sess_p2["sessions"]) == 1
    assert sess_p2["sessions"][0]["id"] == s1["session_id"]
    assert sess_p2["sessions"][0]["state"] == "completed"
    assert sess_p2["sessions"][0]["completed"] is not None

    # /agent/status reflects the most recent acting agent
    status = client.get("/api/v1/agent/status").json()
    assert status["agent_client"] == "codex"
    assert status["last_activity_at"] is not None
    assert status["active"] is True


# ---------------------------------------------------------------------------
# 6. Cross-family review fixes (one behavior test per item)
# ---------------------------------------------------------------------------


def test_review_fix_1_hints_hidden_tests_and_solutions_excluded_from_public_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 1: Exercise payloads never leak hints, hidden tests, or reference solutions; hints come only via request_attempt_hint."""
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="codex", skill_id="sec.hints", title="Hints Boundary", description="Test boundary.", track="security")
    monkeypatch.setattr(svc.controller, "prepare", lambda _ex, files, **_kw: dict(files))
    monkeypatch.setattr(svc.controller, "run", _passing_run)

    created = svc.create_exercise(
        agent_client="codex",
        skill_id="sec.hints",
        exercise_id="ex-secret-hints",
        kind="implementation",
        prompt="Solve it.",
        runner="python",
        starter_files={"solution.py": "def solve(x): return 0\n"},
        public_tests=[{"id": "p1", "input_json": 1, "expected_json": 2}],
        hidden_tests=[{"id": "h1", "input_json": 99, "expected_json": 198}],
        reference_solution={"solution.py": "def solve(x): return x * 2\n"},
        hints={"H1": "SECRET_H1", "H2": "SECRET_H2", "H4": "SECRET_H4"},
    )
    sess = svc.start_session(topic="sec.hints", agent_client="codex")
    att = svc.start_attempt("ex-secret-hints@1", mode="independent", session_id=sess["session"]["session_id"], agent_client="codex")
    fetched_att = svc.get_attempt(att["attempt"]["attempt_id"])
    detail = svc.get_skill_detail("sec.hints")

    payloads = [
        created,
        sess["exercises"][0],
        att["exercise"],
        fetched_att["exercise"],
        detail["exercises"][0],
    ]
    for ex_payload in payloads:
        assert "hints" not in ex_payload
        assert "protected_tests" not in ex_payload
        assert "reference_solution" not in ex_payload
        assert "solution_ref" not in ex_payload
        dumped = json.dumps(ex_payload)
        assert "SECRET_H1" not in dumped
        assert "SECRET_H4" not in dumped
        assert "198" not in dumped
        assert "x * 2" not in dumped

    # Hints are only revealed through request_attempt_hint (after converting independent attempt).
    hint = svc.request_attempt_hint(att["attempt"]["attempt_id"], HintLevel.H1, convert_to_assisted=True, agent_client="codex")
    assert hint["hint_text"] == "SECRET_H1"
    assert hint["attempt"]["is_assisted"] is True


def test_review_fix_2_closed_session_blocks_draft_hint_and_submit(tmp_path: Path) -> None:
    """Fix 2: save_draft, request_attempt_hint, and submit_attempt reject mutations once the session is closed."""
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="codex", skill_id="s.closed", title="Closed", description="Desc.", track="core")
    svc.create_exercise(
        agent_client="codex",
        skill_id="s.closed",
        exercise_id="ex-closed",
        kind="recall",
        prompt="Explain.",
        hints={"H1": "Hint 1"},
    )
    sess = svc.start_session(agent_client="codex")["session"]
    att = svc.start_attempt("ex-closed@1", mode="practice", session_id=sess["session_id"], agent_client="codex")["attempt"]
    svc.advance_session_stage(sess["session_id"], "schedule", allow_skip=True, complete=True, agent_client="codex")

    with pytest.raises(StateTransitionError, match="closed"):
        svc.save_draft(att["attempt_id"], "late edit", agent_client="codex")
    with pytest.raises(StateTransitionError, match="closed"):
        svc.request_attempt_hint(att["attempt_id"], HintLevel.H1, agent_client="codex")
    with pytest.raises(StateTransitionError, match="closed"):
        svc.submit_attempt(att["attempt_id"], submission_content="late submit", agent_client="codex")


def test_review_fix_3_propose_assessment_rejects_executable_exercise_even_if_provisional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 3: _require_proposable_attempt requires a qualitative (manual) exercise, even if runner grade was provisional."""
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="codex", skill_id="s.exec", title="Exec", description="Desc.", track="core")
    monkeypatch.setattr(svc.controller, "prepare", lambda _ex, files, **_kw: dict(files))
    monkeypatch.setattr(svc.controller, "run", _passing_run)

    svc.create_exercise(
        agent_client="codex",
        skill_id="s.exec",
        exercise_id="ex-exec",
        kind="implementation",
        prompt="Implement.",
        runner="python",
        starter_files={"solution.py": "def solve(x): return 0\n"},
        public_tests=[{"id": "p1", "input_json": 1, "expected_json": 1}],
        reference_solution={"solution.py": "def solve(x): return x\n"},
    )

    # Simulate a manual fallback (which yields a provisional/unverified or graded attempt on an executable exercise).
    def _fallback_run(_ws: object, ex: ExerciseVersion, *, attempt_id: str, **_kw: object) -> Run:
        return Run(
            run_id="run-fb",
            attempt_id=attempt_id,
            runner_identity="manual",
            fixture_version=ex.fixture_hash,
            suite_version=ex.test_hash,
            verification_kind=VerificationKind.MANUAL_UNVERIFIED,
            outcome=RunOutcome.PASSED,
            exit_reason="fallback",
            passed_tests=0,
            total_tests=0,
            created_at="2026-06-01T12:00:00+00:00",
        )

    monkeypatch.setattr(svc.controller, "run", _fallback_run)
    att = svc.start_attempt("ex-exec@1", agent_client="codex")["attempt"]
    svc.submit_attempt(att["attempt_id"], submission_content="def solve(x): return x\n", agent_client="codex")
    # Even if we force the stored grade provisional=True, proposing on an executable exercise must still fail.
    with svc.db.transaction() as conn:
        conn.execute("UPDATE grades SET provisional = 1 WHERE attempt_id = ?", (att["attempt_id"],))

    with pytest.raises(StateTransitionError, match="qualitative exercises"):
        svc.propose_assessment(att["attempt_id"], agent_client="codex", result="pass", feedback="Should be blocked.")


def test_review_fix_4_bounded_tool_inputs(tmp_path: Path) -> None:
    """Fix 4: Oversized decision/project fields, invalid assessment_kind, and excessive submission_files are rejected."""
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="codex", skill_id="s.bound", title="Bounds", description="Desc.", track="core")
    svc.create_exercise(agent_client="codex", skill_id="s.bound", exercise_id="ex-bound", kind="recall", prompt="Prompt.")

    # Invalid assessment_kind rejected
    with pytest.raises(ValidationError, match="assessment_kind"):
        svc.start_attempt("ex-bound@1", assessment_kind="bogus_kind", agent_client="codex")

    # Qualitative submission_files key count (>32) and key length (>256) rejected
    att = svc.start_attempt("ex-bound@1", agent_client="codex")["attempt"]
    with pytest.raises(ValidationError, match="maximum file count"):
        svc.submit_attempt(att["attempt_id"], submission_files={f"f{i}.txt": "x" for i in range(33)}, agent_client="codex")
    with pytest.raises(ValidationError, match="256"):
        svc.submit_attempt(att["attempt_id"], submission_files={"a" * 257: "x"}, agent_client="codex")

    # Project alias / ticket bounds
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.local"], check=True, capture_output=True)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.py"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    with pytest.raises(ValidationError, match="alias"):
        svc.add_project(repo, alias="a" * 121, agent_client="codex")
    with pytest.raises(ValidationError, match="ticket_text"):
        svc.add_project(repo, alias="ok", ticket_text="t" * 8001, agent_client="codex")

    proj = svc.add_project(repo, alias="ok", agent_client="codex")["project"]
    with pytest.raises(ValidationError, match="ticket_text"):
        svc.refresh_project(proj["project_id"], ticket_text="t" * 8001, agent_client="codex")

    # Decision text & alternatives bounds
    with pytest.raises(ValidationError, match="question"):
        svc.record_decision(proj["project_id"], "q" * 2001, "opt", "why", agent_client="codex")
    with pytest.raises(ValidationError, match="alternatives"):
        svc.record_decision(
            proj["project_id"], "q", "opt", "why", alternatives=[f"alt-{i}" for i in range(21)], agent_client="codex"
        )


def test_review_fix_5_solution_revealed_event_includes_agent_client(tmp_path: Path) -> None:
    """Fix 5: SOLUTION_REVEALED event on H4 records agent_client."""
    svc = ForgeService(forge_home=tmp_path / "home")
    svc.upsert_skill(agent_client="claude-code", skill_id="s.h4", title="H4", description="Desc.", track="core")
    svc.create_exercise(
        agent_client="claude-code",
        skill_id="s.h4",
        exercise_id="ex-h4",
        kind="recall",
        prompt="Prompt.",
        hints={"H4": "Full answer"},
    )
    att = svc.start_attempt("ex-h4@1", mode="practice", agent_client="claude-code")["attempt"]
    svc.request_attempt_hint(att["attempt_id"], HintLevel.H4, agent_client="claude-code")

    events = svc.store.list_events(event_type=EventType.SOLUTION_REVEALED.value)
    assert len(events) == 1
    assert events[0].payload.get("agent_client") == "claude-code"


def test_review_fix_6_forge_tool_keeps_numeric_string_args_as_strings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fix 6: `forge tool` preserves string-typed parameters like context_summary=42 as strings instead of ints."""
    home = tmp_path / "home"
    svc = ForgeService(forge_home=home)
    sess = svc.start_session(agent_client="codex")["session"]

    rc = cli_main(
        [
            "--home",
            str(home),
            "tool",
            "forge_record_session_context",
            "agent_client=codex",
            f"session_id={sess['session_id']}",
            "context_summary=42",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["context_summary"] == "42"
