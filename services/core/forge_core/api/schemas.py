"""Strict Pydantic request schemas for the FORGE v1 REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from forge_core.domain.models import AssistanceMode, HintLevel, SelfAttestation, SessionStage


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCreateRequest(_StrictRequest):
    path: str = Field(min_length=1)
    alias: str | None = None
    ticket_text: str | None = None


class ProjectRefreshRequest(_StrictRequest):
    ticket_text: str | None = None


class ProjectSkillApprovalRequest(_StrictRequest):
    approved: bool


class DecisionCreateRequest(_StrictRequest):
    question: str = Field(min_length=1)
    chosen_option: str = Field(min_length=1)
    learner_rationale: str = Field(min_length=1)
    alternatives: list[str] = Field(default_factory=list)
    ticket_id: str | None = None
    verification_links: list[str] = Field(default_factory=list)


class HandoffRequest(_StrictRequest):
    ticket_title: str = "Implementation Handoff"
    problem_statement: str = ""
    predictions: list[str] = Field(default_factory=list)
    permitted_paths: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)


class ImportDiffRequest(_StrictRequest):
    commit_ref: str = Field(min_length=1)
    reported_test_output: str | None = None


class SessionCreateRequest(_StrictRequest):
    budget_minutes: int = Field(default=60, ge=1, le=480)
    project_id: str | None = None
    topic: str | None = None
    override_blocked: bool = False


class SessionStageRequest(_StrictRequest):
    stage: SessionStage
    allow_skip: bool = False
    complete: bool = False


class AttemptCreateRequest(_StrictRequest):
    exercise_version_id: str = Field(min_length=1)
    mode: AssistanceMode = AssistanceMode.PRACTICE
    session_id: str | None = None
    self_attestation: SelfAttestation = SelfAttestation.UNKNOWN
    docs_policy: str = "none"
    assessment_kind: str = "practice"


class AttemptDraftRequest(_StrictRequest):
    draft_content: str


class AttemptHintRequest(_StrictRequest):
    level: HintLevel
    convert_to_assisted: bool = False


class AttemptSubmitRequest(_StrictRequest):
    submission_content: str | None = None
    submission_files: dict[str, str] | None = None
    self_attestation: SelfAttestation | None = None
    docs_policy: str | None = None
    idempotency_key: str | None = None
    allow_manual_fallback: bool = False


class AttemptRegradeRequest(_StrictRequest):
    result: Literal["pass", "fail", "provisional"] | None = None
    feedback: str | None = None
    reason: str | None = None


class TutorAskRequest(_StrictRequest):
    attempt_id: str | None = None
    question: str = ""
    skill_id: str | None = None
    mode: AssistanceMode | None = None
    session_id: str | None = None
    hint_level: HintLevel = HintLevel.H0


class InterviewStartRequest(_StrictRequest):
    project_id: str | None = None
    minutes: int = Field(default=20, ge=5, le=180)
    scenario_id: str | None = None
    topic: str | None = None


class EvidenceExportRequest(_StrictRequest):
    project_id: str | None = None
    include_unverified: bool = False
    redact_secrets: bool = True
    edited_markdown: str | None = None


class DataBackupRequest(_StrictRequest):
    dest_path: str = Field(min_length=1)


class DataDeleteRequest(_StrictRequest):
    project_id: str | None = None
    skill_id: str | None = None
    delete_learner: bool = False
    confirm: bool = False


class SettingsUpdateRequest(_StrictRequest):
    learner: dict[str, Any] | None = None
    providers: dict[str, Any] | None = None
    learning: dict[str, Any] | None = None
    runner: dict[str, Any] | None = None
    privacy: dict[str, Any] | None = None
