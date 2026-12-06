"""End-to-end integration tests for the FastAPI REST server and FORGE CLI."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forge_core.api.app import create_app
from forge_core.cli.main import main as cli_main
from forge_core.runner.isolation import check_isolation
from forge_core.services import ForgeService


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_sample_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "FORGE Tester")
    _git(repo, "config", "user.email", "tester@forge.local")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "http_handler.py").write_text(
        "def handle_status(code: int) -> str:\n    return 'ok' if code == 200 else 'err'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src/http_handler.py")
    _git(repo, "commit", "-m", "Initial commit")

    (repo / "src" / "http_handler.py").write_text(
        "def handle_status(code: int) -> str:\n    return 'created' if code == 201 else 'err'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src/http_handler.py")
    _git(repo, "commit", "-m", "Update status handler")
    return _git(repo, "rev-parse", "HEAD")


def test_api_security_and_end_to_end_http_workflow(tmp_path: Path) -> None:
    """Verify loopback/Origin/CSRF enforcement and full HTTP API workflow."""
    forge_home = tmp_path / "forge_home"
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>FORGE UI</body></html>", encoding="utf-8")
    (dist_dir / "app.js").write_text("console.log('forge');", encoding="utf-8")

    svc = ForgeService(forge_home=forge_home)
    app = create_app(svc, static_dist_dir=dist_dir)
    client = TestClient(app)

    # 1. Health + static SPA serving + /api 404 isolation
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    spa = client.get("/skills")
    assert spa.status_code == 200
    assert "FORGE UI" in spa.text
    asset = client.get("/app.js")
    assert asset.status_code == 200
    assert "console.log" in asset.text
    missing_api = client.get("/api/v1/does-not-exist")
    assert missing_api.status_code == 404

    # 2. Security checks: bad Host, bad Origin, missing/invalid CSRF & session tokens -> 403
    assert client.get("/api/v1/mission", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/v1/session/bootstrap", headers={"Origin": "https://evil.example"}).status_code == 403

    repo_dir = tmp_path / "sample_repo"
    commit_sha = _create_sample_repo(repo_dir)

    missing_csrf = client.post("/api/v1/projects", json={"path": str(repo_dir)})
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["error"]["code"] == "FORGE_SECURITY_ERROR"

    boot = client.get("/api/v1/session/bootstrap", headers={"Origin": "http://127.0.0.1:5173"})
    assert boot.status_code == 200
    assert boot.headers.get("cache-control") == "no-store"
    tokens = boot.json()
    headers = {
        "X-Forge-Session": tokens["session_token"],
        "X-Forge-CSRF": tokens["csrf_token"],
        "Origin": "http://localhost:5173",
    }

    bad_origin_post = client.post(
        "/api/v1/projects",
        json={"path": str(repo_dir)},
        headers={**headers, "Origin": "https://evil.example"},
    )
    assert bad_origin_post.status_code == 403

    bad_csrf_post = client.post(
        "/api/v1/projects",
        json={"path": str(repo_dir)},
        headers={"X-Forge-Session": tokens["session_token"], "X-Forge-CSRF": "wrong"},
    )
    assert bad_csrf_post.status_code == 403

    # 3. Empty fresh install: Doctor, Mission, Skills, Activity, Sessions, Agent Status
    doc = client.get("/api/v1/doctor")
    assert doc.status_code == 200
    assert doc.json()["sqlite"]["fts5"] is True

    empty_mission = client.get("/api/v1/mission?minutes=30")
    assert empty_mission.status_code == 200
    assert "provider_status" not in empty_mission.json()
    assert empty_mission.json()["available_minutes"] == 30
    assert empty_mission.json()["recommended_next"] is None
    assert empty_mission.json()["learning_progress"]["total_skills"] == 0
    assert empty_mission.json()["learning_progress"]["fraction"] is None

    assert client.get("/api/v1/skills").json()["skills"] == []
    assert client.get("/api/v1/activity").json()["items"] == []
    assert client.get("/api/v1/sessions").json()["sessions"] == []
    assert client.get("/api/v1/agent/status").json() == {
        "agent_client": None,
        "last_activity_at": None,
        "active": False,
    }

    # Author skills and exercises through ForgeService (as an external agent would).
    svc.upsert_skill(
        agent_client="codex",
        skill_id="fundamentals.http.basics",
        title="HTTP Status Basics",
        description="HTTP status codes and handler contracts.",
        track="fundamentals",
    )
    svc.create_exercise(
        agent_client="codex",
        skill_id="fundamentals.http.basics",
        exercise_id="fund-diag-http",
        kind="diagnostic",
        prompt="Explain the difference between HTTP 400 and 503.",
        hints={"H1": "Compare client vs transient server errors."},
    )
    svc.upsert_skill(
        agent_client="codex",
        skill_id="fundamentals.complexity",
        title="Time Complexity & Deduplication",
        description="Linear-time duplicate detection with hash tables.",
        track="fundamentals",
    )
    svc.add_prerequisite(
        agent_client="codex",
        skill_id="fundamentals.complexity",
        prerequisite_id="fundamentals.http.basics",
    )
    svc.create_exercise(
        agent_client="codex",
        skill_id="fundamentals.complexity",
        exercise_id="fund-recall-complexity",
        kind="recall",
        prompt="State the average-case lookup time of a hash table.",
    )

    mission = client.get("/api/v1/mission?minutes=30")
    assert mission.status_code == 200
    assert "project_completion" in mission.json()
    assert "learning_progress" in mission.json()
    assert mission.json()["learning_progress"]["total_skills"] == 2

    skills = client.get("/api/v1/skills?track=fundamentals")
    assert skills.status_code == 200
    assert len(skills.json()["skills"]) == 2
    assert skills.json()["edges"] == [{"from": "fundamentals.http.basics", "to": "fundamentals.complexity"}]

    detail = client.get("/api/v1/skills/fundamentals.http.basics")
    assert detail.status_code == 200
    assert detail.json()["display_label"] == "unassessed"
    assert detail.json()["p"] is None
    assert "hints" not in detail.json()["exercises"][0]

    # 4. Project import -> approve skill -> decision -> handoff -> import-diff
    proj_resp = client.post(
        "/api/v1/projects",
        json={"path": str(repo_dir), "alias": "sample-http", "ticket_text": "HTTP status handler bug"},
        headers=headers,
    )
    assert proj_resp.status_code == 200
    proj_data = proj_resp.json()
    project_id = proj_data["project"]["project_id"]
    assert proj_data["project_skills"]

    first_ps_id = proj_data["project_skills"][0]["project_skill_id"]
    appr = client.post(
        f"/api/v1/projects/{project_id}/skills/{first_ps_id}/approval",
        json={"approved": True},
        headers=headers,
    )
    assert appr.status_code == 200
    assert appr.json()["approval_status"] == "approved"

    dec = client.post(
        f"/api/v1/projects/{project_id}/decisions",
        json={
            "question": "Status code contract?",
            "chosen_option": "201 for created",
            "learner_rationale": "Matches REST semantics.",
        },
        headers=headers,
    )
    assert dec.status_code == 200

    handoff = client.post(
        f"/api/v1/projects/{project_id}/handoff",
        json={"ticket_title": "Fix status", "problem_statement": "Return 201 on create", "permitted_paths": ["src/http_handler.py"]},
        headers=headers,
    )
    assert handoff.status_code == 200
    assert "src/http_handler.py" in handoff.json()["markdown"]

    diff_pkg = client.post(
        f"/api/v1/projects/{project_id}/import-diff",
        json={"commit_ref": commit_sha, "reported_test_output": "1 passed"},
        headers=headers,
    )
    assert diff_pkg.status_code == 200
    assert diff_pkg.json()["commit_sha"] == commit_sha
    assert diff_pkg.json()["reported_evidence"]["independently_verified"] is False

    # 5. Session -> Attempt -> Hint gate (A07) -> Draft -> Tutor -> Submit -> Regrade
    sess = client.post(
        "/api/v1/sessions",
        json={"budget_minutes": 30, "project_id": project_id, "topic": "fundamentals.http.basics"},
        headers=headers,
    )
    assert sess.status_code == 200
    session_id = sess.json()["session"]["session_id"]

    stage = client.post(
        f"/api/v1/sessions/{session_id}/stage",
        json={"stage": "teach"},
        headers=headers,
    )
    assert stage.status_code == 200
    assert stage.json()["stage"] == "teach"

    att = client.post(
        "/api/v1/attempts",
        json={
            "exercise_version_id": "fund-diag-http@1",
            "mode": "independent",
            "session_id": session_id,
            "self_attestation": "independent",
        },
        headers=headers,
    )
    assert att.status_code == 200
    attempt_id = att.json()["attempt"]["attempt_id"]

    # Independent attempt blocks hints until explicit conversion (409)
    blocked_hint = client.post(
        f"/api/v1/attempts/{attempt_id}/hint",
        json={"level": "H1", "convert_to_assisted": False},
        headers=headers,
    )
    assert blocked_hint.status_code == 409

    draft = client.put(
        f"/api/v1/attempts/{attempt_id}/draft",
        json={"draft_content": "400 is client error, 503 is server unavailable."},
        headers=headers,
    )
    assert draft.status_code == 200

    # FORGE has no in-app tutor; teaching comes from external agents.
    no_tutor = client.post(
        "/api/v1/tutor/ask",
        json={"attempt_id": attempt_id, "question": "What is the answer?"},
        headers=headers,
    )
    assert no_tutor.status_code in (404, 405)

    sub = client.post(
        f"/api/v1/attempts/{attempt_id}/submit",
        json={"idempotency_key": "k1"},
        headers=headers,
    )
    assert sub.status_code == 200
    assert sub.json()["grade"]["result"] == "pending"

    regrade = client.post(
        f"/api/v1/attempts/{attempt_id}/regrade",
        json={"result": "pass", "feedback": "Accurate explanation."},
        headers=headers,
    )
    assert regrade.status_code == 200
    assert regrade.json()["grade"]["result"] == "pass"
    assert client.get("/api/v1/skills/fundamentals.http.basics").json()["p"] == pytest.approx(0.648, abs=1e-6)

    # Idempotent retry does not double-count BKT p
    sub_retry = client.post(
        f"/api/v1/attempts/{attempt_id}/submit",
        json={"idempotency_key": "k1"},
        headers=headers,
    )
    assert sub_retry.status_code == 200
    assert sub_retry.json()["idempotent_replay"] is True
    assert client.get("/api/v1/skills/fundamentals.http.basics").json()["p"] == pytest.approx(0.648, abs=1e-6)

    # Regrading again (fail -> pass) supersedes cleanly without double counting
    regrade_fail = client.post(
        f"/api/v1/attempts/{attempt_id}/regrade",
        json={"result": "fail", "feedback": "Missed idempotency risk."},
        headers=headers,
    )
    assert regrade_fail.status_code == 200
    assert client.get("/api/v1/skills/fundamentals.http.basics").json()["p"] == pytest.approx(0.1552, abs=1e-6)

    regrade_pass = client.post(
        f"/api/v1/attempts/{attempt_id}/regrade",
        json={"result": "pass", "feedback": "Corrected regrade."},
        headers=headers,
    )
    assert regrade_pass.status_code == 200
    assert client.get("/api/v1/skills/fundamentals.http.basics").json()["p"] == pytest.approx(0.648, abs=1e-6)

    # Active run cancellation endpoint signals registered threading.Event
    ev_cancel = threading.Event()
    with svc._runs_lock:
        svc._active_cancel_events["run-live-test"] = ev_cancel
    try:
        cancel_resp = client.post("/api/v1/runs/run-live-test/cancel", headers=headers)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["cancelled"] is True
        assert ev_cancel.is_set()
    finally:
        with svc._runs_lock:
            svc._active_cancel_events.pop("run-live-test", None)

    # Executable Docker submission if isolation is available
    iso = check_isolation(svc.config.runner)
    if iso.available and iso.images_ready.get(svc.config.runner.polyglot_image):
        py_solution = (
            "def solve(data):\n"
            "    seen = {}\n"
            "    for idx, val in enumerate(data['values']):\n"
            "        if val in seen:\n"
            "            return {'found': True, 'first_index': seen[val], 'second_index': idx, 'value': val}\n"
            "        seen[val] = idx\n"
            "    return {'found': False, 'first_index': -1, 'second_index': -1, 'value': None}\n"
        )
        svc.create_exercise(
            agent_client="codex",
            skill_id="fundamentals.complexity",
            exercise_id="fund-transfer-complexity",
            kind="transfer",
            prompt="Return first duplicate indices in O(n).",
            runner="python",
            starter_files={"solution.py": "def solve(data):\n    return None\n"},
            public_tests=[
                {
                    "id": "dup",
                    "input_json": {"values": [3, 1, 3]},
                    "expected_json": {"found": True, "first_index": 0, "second_index": 2, "value": 3},
                }
            ],
            hidden_tests=[
                {
                    "id": "none",
                    "input_json": {"values": [1, 2, 3]},
                    "expected_json": {"found": False, "first_index": -1, "second_index": -1, "value": None},
                }
            ],
            reference_solution={"solution.py": py_solution},
        )
        att_py = client.post(
            "/api/v1/attempts",
            json={
                "exercise_version_id": "fund-transfer-complexity@1",
                "mode": "independent",
                "session_id": session_id,
                "self_attestation": "independent",
            },
            headers=headers,
        )
        assert att_py.status_code == 200
        py_id = att_py.json()["attempt"]["attempt_id"]
        py_sub = client.post(
            f"/api/v1/attempts/{py_id}/submit",
            json={
                "submission_content": py_solution,
                "idempotency_key": "py-k1",
            },
            headers=headers,
        )
        assert py_sub.status_code == 200
        assert py_sub.json()["run"]["outcome"] == "passed"
        assert py_sub.json()["run"]["test_author"] == "codex"
        assert py_sub.json()["grade"]["result"] == "pass"

    # 6. Reviews, Interviews, Activity, Sessions, Agent Status, ML Lab, Evidence, Settings, Backup, Delete
    assert client.get("/api/v1/reviews/due").status_code == 200
    iv_scenarios = client.get("/api/v1/interviews/scenarios")
    assert iv_scenarios.status_code == 200
    assert len(iv_scenarios.json()["scenarios"]) >= 2

    activity = client.get("/api/v1/activity?limit=5")
    assert activity.status_code == 200
    assert len(activity.json()["items"]) == 5

    sessions_list = client.get("/api/v1/sessions?limit=5")
    assert sessions_list.status_code == 200
    assert len(sessions_list.json()["sessions"]) >= 1

    agent_status = client.get("/api/v1/agent/status")
    assert agent_status.status_code == 200
    assert agent_status.json()["agent_client"] == "codex"
    assert agent_status.json()["last_activity_at"] is not None

    iv_start = client.post(
        "/api/v1/interviews/start",
        json={"project_id": project_id, "minutes": 20},
        headers=headers,
    )
    assert iv_start.status_code == 200
    assert iv_start.json()["attempt"]["mode"] == "independent"

    ml_lab = client.get("/api/v1/ml-lab/run")
    assert ml_lab.status_code == 200
    assert ml_lab.json()["synthetic"] is True

    ev = client.get(f"/api/v1/evidence?project_id={project_id}")
    assert ev.status_code == 200
    assert len(ev.json()["attempts"]) >= 1

    export_resp = client.post(
        "/api/v1/evidence/export",
        json={"project_id": project_id, "include_unverified": True},
        headers=headers,
    )
    assert export_resp.status_code == 200
    assert "FORGE Evidence Portfolio" in export_resp.json()["markdown"]

    settings_get = client.get("/api/v1/settings")
    assert settings_get.status_code == 200
    settings_put = client.put(
        "/api/v1/settings",
        json={"learner": {"daily_minutes": 45}},
        headers=headers,
    )
    assert settings_put.status_code == 200
    assert settings_put.json()["config"]["learner"]["daily_minutes"] == 45

    secret_put = client.put(
        "/api/v1/settings",
        json={"learner": {"api_key": "sk-must-not-store"}},
        headers=headers,
    )
    assert secret_put.status_code == 400

    legacy_put = client.put("/api/v1/settings", json={"providers": {"active": "openai"}}, headers=headers)
    assert legacy_put.status_code == 422

    backup_resp = client.post(
        "/api/v1/data/backup",
        json={"dest_path": "http-backup.db"},
        headers=headers,
    )
    assert backup_resp.status_code == 200
    assert Path(backup_resp.json()["backup_path"]).is_file()

    del_unconfirmed = client.post(
        "/api/v1/data/delete",
        json={"project_id": project_id, "confirm": False},
        headers=headers,
    )
    assert del_unconfirmed.status_code == 422

    del_ok = client.post(
        "/api/v1/data/delete",
        json={"project_id": project_id, "confirm": True},
        headers=headers,
    )
    assert del_ok.status_code == 200
    assert client.get("/api/v1/projects").json()["projects"] == []


def test_cli_end_to_end_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Exercise all CLI subcommands and destructive --yes confirmation guards."""
    forge_home = tmp_path / "cli_home"
    repo_dir = tmp_path / "cli_repo"
    commit_sha = _create_sample_repo(repo_dir)

    assert cli_main(["--home", str(forge_home), "init"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["skills_count"] == 0
    assert init_out["exercises_count"] == 0

    # Author a skill and exercise via `forge tool`
    assert (
        cli_main(
            [
                "--home",
                str(forge_home),
                "tool",
                "forge_upsert_skill",
                "agent_client=cli-agent",
                "skill_id=fundamentals.http.basics",
                "title=HTTP Basics",
                "description=HTTP status semantics",
                "track=fundamentals",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli_main(
            [
                "--home",
                str(forge_home),
                "tool",
                "forge_create_exercise",
                "agent_client=cli-agent",
                "skill_id=fundamentals.http.basics",
                "exercise_id=fund-diag-http",
                "kind=diagnostic",
                "prompt=Explain HTTP 400 vs 503.",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "content", "purge-preloaded", "--dry-run", "--json"]) == 0
    purge_out = json.loads(capsys.readouterr().out)
    assert purge_out["dry_run"] is True
    assert purge_out["would_delete"]["skills"] == 0

    assert cli_main(["--home", str(forge_home), "doctor", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["sqlite"]["fts5"] is True

    assert cli_main(["--home", str(forge_home), "project", "add", str(repo_dir), "--alias", "cli-proj"]) == 0
    proj = json.loads(capsys.readouterr().out)
    proj_id = proj["project"]["project_id"]

    assert cli_main(["--home", str(forge_home), "project", "refresh", proj_id]) == 0
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "mission", "--minutes", "60", "--project", proj_id, "--json"]) == 0
    mission = json.loads(capsys.readouterr().out)
    assert mission["current_project"]["project_id"] == proj_id

    assert cli_main(["--home", str(forge_home), "learn", "--topic", "fundamentals.http.basics", "--minutes", "30"]) == 0
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "review", "--due", "--json"]) == 0
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "interview", "--project", proj_id, "--minutes", "20"]) == 0
    capsys.readouterr()

    handoff_out = tmp_path / "handoff.md"
    assert cli_main(["--home", str(forge_home), "handoff", proj_id, "--ticket", "Fix HTTP status", "--out", str(handoff_out)]) == 0
    capsys.readouterr()
    assert handoff_out.is_file()
    assert "Fix HTTP status" in handoff_out.read_text(encoding="utf-8")

    assert cli_main(["--home", str(forge_home), "import-diff", proj_id, "--commit", commit_sha, "--report", "2 passed"]) == 0
    diff_out = json.loads(capsys.readouterr().out)
    assert diff_out["commit_sha"] == commit_sha

    ev_out = tmp_path / "portfolio.md"
    assert cli_main(["--home", str(forge_home), "evidence", "export", "--project", proj_id, "--out", str(ev_out)]) == 0
    capsys.readouterr()
    assert ev_out.is_file()

    backup_out = tmp_path / "cli_backup.db"
    assert cli_main(["--home", str(forge_home), "backup", "--out", str(backup_out)]) == 0
    capsys.readouterr()
    assert backup_out.is_file()

    # Destructive commands require --yes
    assert cli_main(["--home", str(forge_home), "restore", "--in", str(backup_out)]) == 2
    assert cli_main(["--home", str(forge_home), "delete", "--project", proj_id]) == 2
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "delete", "--project", proj_id, "--yes"]) == 0
    capsys.readouterr()

    assert cli_main(["--home", str(forge_home), "restore", "--in", str(backup_out), "--yes"]) == 0
    capsys.readouterr()
