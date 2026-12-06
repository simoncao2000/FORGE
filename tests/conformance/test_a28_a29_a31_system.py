"""System conformance tests for SPEC Section 12 gates A28, A29, and A31."""

from __future__ import annotations

import importlib.util
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from forge_core.config import resolve_repo_root
from forge_core.domain.events import EventType
from forge_core.domain.models import AssistanceMode, HintLevel, Learner, SelfAttestation
from forge_core.errors import ValidationError
from forge_core.services import ForgeService


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path, filename: str, content: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "FORGE Tester")
    _git(repo, "config", "user.email", "tester@forge.local")
    file_path = repo / filename
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"Add {filename}")
    return _git(repo, "rev-parse", "HEAD")


def _load_measure_perf() -> Any:
    script_path = resolve_repo_root() / "scripts" / "measure_perf.py"
    spec = importlib.util.spec_from_file_location("measure_perf", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_system_skills(svc: ForgeService) -> None:
    svc.upsert_skill(
        agent_client="agent-a",
        skill_id="fundamentals.http.basics",
        title="HTTP Status Basics",
        description="HTTP status codes and semantics.",
        track="fundamentals",
    )
    svc.create_exercise(
        agent_client="agent-a",
        skill_id="fundamentals.http.basics",
        exercise_id="fund-diag-http",
        kind="diagnostic",
        prompt="Explain the difference between HTTP 400 and 503.",
        hints={"H1": "Compare client vs server responsibility."},
    )
    svc.upsert_skill(
        agent_client="agent-a",
        skill_id="fundamentals.debugging.hypotheses",
        title="Debugging Hypotheses",
        description="Form falsifiable hypotheses before editing.",
        track="fundamentals",
    )
    svc.create_exercise(
        agent_client="agent-a",
        skill_id="fundamentals.debugging.hypotheses",
        exercise_id="fund-debug-hypotheses",
        kind="debugging",
        prompt="Outline a falsifiable hypothesis for a flaky retry.",
        hints={"H1": "State what evidence would falsify your guess."},
    )
    svc.upsert_skill(
        agent_client="agent-a",
        skill_id="rust.ownership.moves",
        title="Rust Ownership and Moves",
        description="Borrowing and move semantics in Rust.",
        track="rust",
    )
    svc.create_exercise(
        agent_client="agent-a",
        skill_id="rust.ownership.moves",
        exercise_id="rust-recall-moves",
        kind="recall",
        prompt="Explain when a value moves vs borrows in Rust.",
        hints={"H1": "Check Copy vs non-Copy types."},
    )


def test_a28_restart_mid_session_and_backup_restore(tmp_path: Path) -> None:
    """A28: Restarting mid-session and restoring a backup consistently recover attempts, assistance, reviews, and masteries."""
    forge_home = tmp_path / "forge_home"
    svc = ForgeService(forge_home=forge_home)
    svc.init_workspace()
    _seed_system_skills(svc)

    # 1. Create a graded independent pass so mastery + scheduled review exist.
    sess_done = svc.start_session(topic="fundamentals.http.basics", budget_minutes=30)
    att_done = svc.start_attempt(
        "fund-diag-http@1",
        mode=AssistanceMode.INDEPENDENT,
        session_id=sess_done["session"]["session_id"],
        self_attestation=SelfAttestation.INDEPENDENT,
    )
    done_id = att_done["attempt"]["attempt_id"]
    svc.submit_attempt(done_id, submission_content="400 is client error; 503 is transient server error.")
    svc.regrade_attempt(done_id, result="pass", feedback="Clear distinction.")

    # 2. Start a second session mid-flight with saved draft + explicit assisted hint conversion.
    sess_mid = svc.start_session(topic="fundamentals.debugging.hypotheses", budget_minutes=30)
    mid_sess_id = sess_mid["session"]["session_id"]
    svc.advance_session_stage(mid_sess_id, "teach")

    ex_mid_id = next(
        evid for evid, ex in svc.curriculum.exercises.items() if ex.skill_id == "fundamentals.debugging.hypotheses"
    )
    att_mid = svc.start_attempt(
        ex_mid_id,
        mode=AssistanceMode.INDEPENDENT,
        session_id=mid_sess_id,
        self_attestation=SelfAttestation.INDEPENDENT,
    )
    mid_id = att_mid["attempt"]["attempt_id"]
    svc.save_draft(mid_id, "# in-progress work before shutdown")
    svc.request_attempt_hint(mid_id, HintLevel.H1, convert_to_assisted=True)

    # 3. Simulate process restart by instantiating a brand-new ForgeService against same FORGE_HOME.
    restarted = ForgeService(forge_home=forge_home)
    recovered_sess = restarted.get_session(mid_sess_id)
    assert recovered_sess["session"]["stage"] == "teach"
    assert recovered_sess["session"]["state"] == "active"

    recovered_att = restarted.get_attempt(mid_id)
    assert recovered_att["attempt"]["state"] == "active"
    assert recovered_att["attempt"]["mode"] == "independent"
    assert recovered_att["attempt"]["is_assisted"] is True
    assert recovered_att["attempt"]["highest_hint_level"] == "H1"
    assert recovered_att["attempt"]["draft_content"] == "# in-progress work before shutdown"
    assert len(recovered_att["attempt"]["hint_history"]) == 1

    skill_before = restarted.get_skill_detail("fundamentals.http.basics")
    assert skill_before["p"] == pytest.approx(0.648, abs=1e-6)
    assert skill_before["next_review_date"] is not None

    # 4. Create atomic backup, wipe/corrupt active state, then restore backup and confirm full recovery.
    backup_file = tmp_path / "forge-backup.db"
    restarted.backup_data(backup_file)
    assert backup_file.is_file()

    restarted.delete_data(delete_learner=True, confirm=True)
    assert restarted.get_active_learner() is None
    with sqlite3.connect(restarted.db.db_path) as raw_conn:
        assert raw_conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0

    restarted.restore_data(backup_file)
    after_restore = ForgeService(forge_home=forge_home)
    assert after_restore.get_active_learner() is not None

    restored_att = after_restore.get_attempt(mid_id)
    assert restored_att["attempt"]["is_assisted"] is True
    assert restored_att["attempt"]["highest_hint_level"] == "H1"
    assert restored_att["attempt"]["draft_content"] == "# in-progress work before shutdown"

    restored_skill = after_restore.get_skill_detail("fundamentals.http.basics")
    assert restored_skill["p"] == pytest.approx(0.648, abs=1e-6)
    assert restored_skill["next_review_date"] == skill_before["next_review_date"]


def test_a29_scoped_deletion_rebuilds_views(tmp_path: Path) -> None:
    """A29: Scoped deletion removes targeted events/chunks/views, logs DataDeleted, and preserves remaining state."""
    forge_home = tmp_path / "forge_home"
    svc = ForgeService(forge_home=forge_home)
    svc.init_workspace()
    _seed_system_skills(svc)
    learner = svc.ensure_learner()

    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _init_git_repo(repo_a, "src/alpha.py", "ALPHA_UNIQUE_TOKEN = 'proj_a_cache_lifecycle'\n")
    _init_git_repo(repo_b, "src/beta.py", "BETA_UNIQUE_TOKEN = 'proj_b_rls_owner_policy'\n")

    proj_a = svc.add_project(repo_a, alias="alpha", ticket_text="http status alpha")
    proj_b = svc.add_project(repo_b, alias="beta", ticket_text="rust borrowing beta")
    proj_a_id = proj_a["project"]["project_id"]
    proj_b_id = proj_b["project"]["project_id"]

    svc.record_decision(
        proj_a_id,
        question="Cache ownership?",
        chosen_option="Controller owns cache",
        learner_rationale="Avoids leaked handles across view switches.",
    )
    svc.record_decision(
        proj_b_id,
        question="Borrow scope?",
        chosen_option="Immutable borrow",
        learner_rationale="Prevents unnecessary clone.",
    )

    # Create independent graded evidence for two different skills inside the two project sessions.
    sess_a = svc.start_session(project_id=proj_a_id, topic="fundamentals.http.basics", budget_minutes=30)
    att_a = svc.start_attempt(
        "fund-diag-http@1",
        mode=AssistanceMode.INDEPENDENT,
        session_id=sess_a["session"]["session_id"],
        self_attestation=SelfAttestation.INDEPENDENT,
    )
    att_a_id = att_a["attempt"]["attempt_id"]
    svc.submit_attempt(att_a_id, submission_content="400 vs 503 explanation.")
    svc.regrade_attempt(att_a_id, result="pass")

    ex_b_id = next(
        evid for evid, ex in svc.curriculum.exercises.items() if ex.skill_id == "rust.ownership.moves" and ex.runner == "manual"
    )
    sess_b = svc.start_session(project_id=proj_b_id, topic="rust.ownership.moves", budget_minutes=30)
    att_b = svc.start_attempt(
        ex_b_id,
        mode=AssistanceMode.INDEPENDENT,
        session_id=sess_b["session"]["session_id"],
        self_attestation=SelfAttestation.INDEPENDENT,
    )
    att_b_id = att_b["attempt"]["attempt_id"]
    svc.submit_attempt(att_b_id, submission_content="Ownership transfers unless explicitly borrowed.")
    svc.regrade_attempt(att_b_id, result="pass")

    assert svc.search_sources("ALPHA_UNIQUE_TOKEN")
    assert svc.search_sources("BETA_UNIQUE_TOKEN")
    assert svc.get_skill_detail("fundamentals.http.basics")["p"] is not None
    assert svc.get_skill_detail("rust.ownership.moves")["p"] is not None

    with pytest.raises(ValidationError, match="confirm=True"):
        svc.delete_data(project_id=proj_a_id, confirm=False)

    # 1. Delete project_a scope; project_b and rust skill must stay intact.
    res_proj = svc.delete_data(project_id=proj_a_id, confirm=True)
    assert res_proj["scope"] == "project"
    assert [p["project_id"] for p in svc.list_projects()] == [proj_b_id]
    assert svc.search_sources("ALPHA_UNIQUE_TOKEN") == []
    assert svc.search_sources("BETA_UNIQUE_TOKEN")

    assert svc.get_skill_detail("fundamentals.http.basics")["p"] is None
    assert svc.get_skill_detail("fundamentals.http.basics")["evidence_count"] == 0
    assert svc.get_skill_detail("rust.ownership.moves")["p"] == pytest.approx(0.648, abs=1e-6)

    del_events = svc.store.list_events(learner.learner_id, event_type=EventType.DATA_DELETED.value)
    assert len(del_events) == 1
    assert del_events[0].payload["project_id"] == proj_a_id

    # Verify zero orphaned project_a artifacts in SQLite.
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE project_id = ?", (proj_a_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM decisions WHERE project_id = ?", (proj_a_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions WHERE project_id = ?", (proj_a_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM source_chunks WHERE project_id = ?", (proj_a_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE attempt_id = ?", (att_a_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM grades WHERE attempt_id = ?", (att_a_id,)).fetchone()[0] == 0

    # 2. Delete remaining skill scope and confirm replay removes its views & logs DataDeleted.
    svc.delete_data(skill_id="rust.ownership.moves", confirm=True)
    assert svc.get_skill_detail("rust.ownership.moves")["p"] is None
    assert svc.list_due_reviews()["due"] == []
    assert svc.list_due_reviews()["upcoming"] == []
    assert len(svc.store.list_events(learner.learner_id, event_type=EventType.DATA_DELETED.value)) == 2


def test_a31_performance_budgets() -> None:
    """A31: Cold start < 10s, 1,000-skill Scheduler.plan() < 1.0s, and idle server RSS < 1024 MiB."""
    perf = _load_measure_perf()
    metrics = perf.measure_all()
    assert metrics["cold_start_seconds"] < 10.0
    assert metrics["scheduler_1000_skills_seconds"] < 1.0
    assert metrics["idle_server_rss_mib"] < 1024.0
    assert metrics["passed"] is True
