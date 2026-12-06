"""Typed FastAPI v1 API routes delegating directly to ForgeService."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from forge_core import __version__
from forge_core.api.schemas import (
    AttemptCreateRequest,
    AttemptDraftRequest,
    AttemptHintRequest,
    AttemptRegradeRequest,
    AttemptSubmitRequest,
    DataBackupRequest,
    DataDeleteRequest,
    DecisionCreateRequest,
    EvidenceExportRequest,
    HandoffRequest,
    ImportDiffRequest,
    InterviewStartRequest,
    ProjectCreateRequest,
    ProjectRefreshRequest,
    ProjectSkillApprovalRequest,
    SessionCreateRequest,
    SessionStageRequest,
    SettingsUpdateRequest,
)
from forge_core.errors import SecurityError, ValidationError
from forge_core.services import ForgeService

router = APIRouter(prefix="/api/v1")


def _svc(request: Request) -> ForgeService:
    return request.app.state.service  # type: ignore[no-any-return]


@router.get("/health")
def get_health(request: Request) -> dict[str, Any]:
    svc = _svc(request)
    return {
        "status": "ok",
        "version": __version__,
        "isolation_ready": svc.get_isolation_ready(),
        "runner_mode": svc.config.runner.mode,
    }


@router.get("/session/bootstrap")
def session_bootstrap(request: Request) -> JSONResponse:
    svc = _svc(request)
    payload = {
        "session_token": request.app.state.session_token,
        "csrf_token": request.app.state.csrf_token,
        "header_names": {
            "session": "X-Forge-Session",
            "csrf": "X-Forge-CSRF",
        },
        "learner_initialized": svc.get_active_learner() is not None,
    }
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


@router.get("/doctor")
def get_doctor(request: Request) -> dict[str, Any]:
    return _svc(request).doctor()


@router.get("/mission")
def get_mission(
    request: Request,
    minutes: int = Query(default=60, ge=5, le=480),
    project_id: str | None = Query(default=None),
    override_blocked: bool = Query(default=False),
) -> dict[str, Any]:
    return _svc(request).get_mission(
        minutes=minutes,
        project_id=project_id,
        override_blocked=override_blocked,
    )


@router.get("/skills")
def list_skills(
    request: Request,
    track: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    return _svc(request).list_skills(track=track, q=q)


@router.get("/skills/{skill_id}")
def get_skill_detail(request: Request, skill_id: str) -> dict[str, Any]:
    return _svc(request).get_skill_detail(skill_id)


@router.get("/sources/search")
def search_sources(
    request: Request,
    q: str = Query(..., min_length=1),
    project_id: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    limit: int = Query(default=8, ge=1, le=50),
) -> dict[str, Any]:
    chunks = _svc(request).search_sources(q, project_id=project_id, scope=scope, limit=limit)
    return {"query": q, "chunks": chunks}


@router.get("/projects")
def list_projects(request: Request) -> dict[str, Any]:
    return {"projects": _svc(request).list_projects()}


@router.post("/projects")
def create_project(request: Request, body: ProjectCreateRequest) -> dict[str, Any]:
    return _svc(request).add_project(body.path, alias=body.alias, ticket_text=body.ticket_text)


@router.post("/projects/{project_id}/refresh")
def refresh_project(
    request: Request,
    project_id: str,
    body: ProjectRefreshRequest | None = None,
) -> dict[str, Any]:
    return _svc(request).refresh_project(project_id, ticket_text=body.ticket_text if body else None)


@router.get("/projects/{project_id}")
def get_project(request: Request, project_id: str) -> dict[str, Any]:
    return _svc(request).get_project(project_id)


@router.post("/projects/{project_id}/skills/{project_skill_id}/approval")
def approve_project_skill(
    request: Request,
    project_id: str,
    project_skill_id: str,
    body: ProjectSkillApprovalRequest,
) -> dict[str, Any]:
    return _svc(request).approve_project_skill(project_id, project_skill_id, body.approved)


@router.post("/projects/{project_id}/decisions")
def record_decision(
    request: Request,
    project_id: str,
    body: DecisionCreateRequest,
) -> dict[str, Any]:
    return _svc(request).record_decision(
        project_id=project_id,
        question=body.question,
        chosen_option=body.chosen_option,
        learner_rationale=body.learner_rationale,
        alternatives=body.alternatives,
        ticket_id=body.ticket_id,
        verification_links=body.verification_links,
    )


@router.post("/projects/{project_id}/handoff")
def export_handoff(request: Request, project_id: str, body: HandoffRequest) -> dict[str, Any]:
    return _svc(request).export_handoff(
        project_id=project_id,
        ticket_title=body.ticket_title,
        problem_statement=body.problem_statement,
        predictions=body.predictions,
        permitted_paths=body.permitted_paths,
        acceptance_criteria=body.acceptance_criteria,
        risks=body.risks,
    )


@router.post("/projects/{project_id}/import-diff")
def import_diff(request: Request, project_id: str, body: ImportDiffRequest) -> dict[str, Any]:
    return _svc(request).import_diff(
        project_id=project_id,
        commit_ref=body.commit_ref,
        reported_test_output=body.reported_test_output,
    )


@router.get("/sessions")
def list_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return _svc(request).list_sessions(limit=limit, before=before, project_id=project_id)


@router.post("/sessions")
def start_session(request: Request, body: SessionCreateRequest) -> dict[str, Any]:
    return _svc(request).start_session(
        budget_minutes=body.budget_minutes,
        project_id=body.project_id,
        topic=body.topic,
        override_blocked=body.override_blocked,
    )


@router.get("/sessions/{session_id}")
def get_session(request: Request, session_id: str) -> dict[str, Any]:
    return _svc(request).get_session(session_id)


@router.post("/sessions/{session_id}/stage")
def advance_session_stage(
    request: Request,
    session_id: str,
    body: SessionStageRequest,
) -> dict[str, Any]:
    return _svc(request).advance_session_stage(
        session_id=session_id,
        target_stage=body.stage,
        allow_skip=body.allow_skip,
        complete=body.complete,
    )


@router.post("/attempts")
def start_attempt(request: Request, body: AttemptCreateRequest) -> dict[str, Any]:
    return _svc(request).start_attempt(
        exercise_version_id=body.exercise_version_id,
        mode=body.mode,
        session_id=body.session_id,
        self_attestation=body.self_attestation,
        docs_policy=body.docs_policy,
        assessment_kind=body.assessment_kind,
    )


@router.get("/attempts/{attempt_id}")
def get_attempt(request: Request, attempt_id: str) -> dict[str, Any]:
    return _svc(request).get_attempt(attempt_id)


@router.put("/attempts/{attempt_id}/draft")
def save_draft(request: Request, attempt_id: str, body: AttemptDraftRequest) -> dict[str, Any]:
    return _svc(request).save_draft(attempt_id, body.draft_content)


@router.post("/attempts/{attempt_id}/hint")
def request_hint(request: Request, attempt_id: str, body: AttemptHintRequest) -> dict[str, Any]:
    return _svc(request).request_attempt_hint(
        attempt_id,
        body.level,
        convert_to_assisted=body.convert_to_assisted,
    )


@router.post("/attempts/{attempt_id}/submit")
def submit_attempt(request: Request, attempt_id: str, body: AttemptSubmitRequest) -> dict[str, Any]:
    return _svc(request).submit_attempt(
        attempt_id=attempt_id,
        submission_content=body.submission_content,
        submission_files=body.submission_files,
        self_attestation=body.self_attestation,
        docs_policy=body.docs_policy,
        idempotency_key=body.idempotency_key,
        allow_manual_fallback=body.allow_manual_fallback,
    )


@router.post("/attempts/{attempt_id}/regrade")
def regrade_attempt(request: Request, attempt_id: str, body: AttemptRegradeRequest) -> dict[str, Any]:
    return _svc(request).regrade_attempt(
        attempt_id=attempt_id,
        result=body.result,
        feedback=body.feedback,
        reason=body.reason,
    )


@router.post("/runs/{run_id}/cancel")
def cancel_run(request: Request, run_id: str) -> dict[str, Any]:
    return _svc(request).cancel_run(run_id)


@router.get("/reviews/due")
def list_due_reviews(request: Request) -> dict[str, Any]:
    return _svc(request).list_due_reviews()


@router.get("/interviews/scenarios")
def list_interview_scenarios(request: Request) -> dict[str, Any]:
    return {"scenarios": _svc(request).list_interview_scenarios()}


@router.post("/interviews/start")
def start_interview(request: Request, body: InterviewStartRequest) -> dict[str, Any]:
    return _svc(request).start_interview(
        project_id=body.project_id,
        minutes=body.minutes,
        scenario_id=body.scenario_id,
        topic=body.topic,
    )


@router.get("/activity")
def list_activity(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None),
    since: int | None = Query(default=None),
    type: str | None = Query(default=None),
    skill_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return _svc(request).list_activity(
        limit=limit,
        before=before,
        since=since,
        event_type=type,
        skill_id=skill_id,
    )


@router.get("/agent/status")
def get_agent_status(request: Request) -> dict[str, Any]:
    return _svc(request).get_agent_status()


@router.get("/evidence")
def list_evidence(
    request: Request,
    project_id: str | None = Query(default=None),
    skill_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return _svc(request).list_evidence(project_id=project_id, skill_id=skill_id)


@router.post("/evidence/export")
def export_evidence(request: Request, body: EvidenceExportRequest) -> dict[str, Any]:
    return _svc(request).export_portfolio(
        project_id=body.project_id,
        include_unverified=body.include_unverified,
        redact_secrets=body.redact_secrets,
        edited_markdown=body.edited_markdown,
    )


@router.get("/ml-lab/run")
def run_ml_lab(request: Request, seed: int = Query(default=42)) -> dict[str, Any]:
    return _svc(request).run_ml_lab(seed=seed)


@router.post("/data/backup")
def backup_data(request: Request, body: DataBackupRequest) -> dict[str, Any]:
    svc = _svc(request)
    raw_dest = body.dest_path.strip()
    if not raw_dest:
        raise ValidationError("Backup dest_path must not be empty.")
    dest = Path(raw_dest)
    if not dest.is_absolute():
        if ".." in dest.parts:
            raise SecurityError("Relative backup dest_path must not contain '..'.")
        backups_dir = (svc.forge_home / "backups").resolve()
        resolved_dest = (backups_dir / dest).resolve()
        if not resolved_dest.is_relative_to(backups_dir):
            raise SecurityError("Backup path escaped backups directory.")
        dest = resolved_dest
    return svc.backup_data(dest)


@router.post("/data/delete")
def delete_data(request: Request, body: DataDeleteRequest) -> dict[str, Any]:
    return _svc(request).delete_data(
        project_id=body.project_id,
        skill_id=body.skill_id,
        delete_learner=body.delete_learner,
        confirm=body.confirm,
    )


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    return _svc(request).get_settings()


@router.put("/settings")
def update_settings(request: Request, body: SettingsUpdateRequest) -> dict[str, Any]:
    patch = body.model_dump(exclude_none=True)
    return _svc(request).update_settings(patch)
