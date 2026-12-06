"""Typed domain models representing all 15 durable FORGE entities."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ObjectiveKind(StrEnum):
    CONCEPTUAL = "conceptual"
    IMPLEMENTATION = "implementation"
    DEBUGGING = "debugging"
    TRANSFER = "transfer"


class ExerciseKind(StrEnum):
    SHORT_EXPLANATION = "short_explanation"
    PREDICT_OUTPUT = "predict_output"
    CODE_COMPLETION = "code_completion"
    IMPLEMENTATION = "implementation"
    DEBUGGING = "debugging"
    CODE_REVIEW = "code_review"
    TRADE_OFF = "trade_off"
    TRANSFER = "transfer"
    DIAGNOSTIC = "diagnostic"
    RECALL = "recall"


class AssistanceMode(StrEnum):
    TUTOR = "tutor"
    PRACTICE = "practice"
    INDEPENDENT = "independent"
    BUILD = "build"


class HintLevel(StrEnum):
    H0 = "H0"  # No hint
    H1 = "H1"  # Conceptual question
    H2 = "H2"  # Direction
    H3 = "H3"  # Pseudocode
    H4 = "H4"  # Complete solution


HINT_ORDER: dict[HintLevel, int] = {
    HintLevel.H0: 0,
    HintLevel.H1: 1,
    HintLevel.H2: 2,
    HintLevel.H3: 3,
    HintLevel.H4: 4,
}


class AttemptState(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    SUBMITTED = "submitted"
    EVALUATING = "evaluating"
    GRADED = "graded"
    ABANDONED = "abandoned"
    EVALUATION_FAILED = "evaluation_failed"


class SessionStage(StrEnum):
    DIAGNOSE = "diagnose"
    TEACH = "teach"
    PREDICT = "predict"
    PRACTICE = "practice"
    FEEDBACK = "feedback"
    TRANSFER = "transfer"
    SCHEDULE = "schedule"


class SessionState(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class SelfAttestation(StrEnum):
    INDEPENDENT = "independent"
    DOCS_ONLY = "docs_only"
    AI_ASSISTED = "ai_assisted"
    PREFER_NOT_TO_SAY = "prefer_not_to_say"
    UNKNOWN = "unknown"


class RunOutcome(StrEnum):
    PASSED = "passed"
    FAILED_ASSERTIONS = "failed_assertions"
    COMPILE_ERROR = "compile_error"
    RUNTIME_ERROR = "runtime_error"
    TIMEOUT = "timeout"
    RESOURCE_LIMIT = "resource_limit"
    CANCELLED = "cancelled"
    INFRA_ERROR = "infra_error"


class VerificationKind(StrEnum):
    VERIFIED_EXECUTION = "verified_execution"
    SIMULATED_ENVIRONMENT = "simulated_environment"
    REAL_LIBRARY_EXECUTION = "real_library_execution"
    RUBRIC_ONLY = "rubric_only"
    MANUAL_UNVERIFIED = "manual_unverified"
    # Evidence sources that never come from FORGE's own runner.
    MODEL_JUDGMENT = "model_judgment"
    LEARNER_SELF_ATTESTATION = "learner_self_attestation"


AGENT_EVIDENCE_SOURCES = frozenset(
    {VerificationKind.MODEL_JUDGMENT, VerificationKind.LEARNER_SELF_ATTESTATION}
)


class MasteryLabel(StrEnum):
    UNASSESSED = "unassessed"
    EMERGING = "emerging"
    PRACTICING = "practicing"
    INDEPENDENTLY_DEMONSTRATED = "independently_demonstrated"
    REVIEW_DUE = "review_due"


class ReviewState(StrEnum):
    SCHEDULED = "scheduled"
    DUE = "due"
    COMPLETED = "completed"


class BKTParams(BaseModel):
    p0: float = 0.25
    T: float = 0.12
    G: float = 0.20
    S: float = 0.10


class Citation(BaseModel):
    source_kind: str  # "repo_file" | "doc_chunk" | "submission" | "runner_output"
    ref: str
    span_start: int | None = None
    span_end: int | None = None
    excerpt_hash: str | None = None


class RubricItemResult(BaseModel):
    criterion_id: str
    passed: bool
    mandatory: bool = True
    rationale: str = ""
    citations: list[Citation] = Field(default_factory=list)


class ContentOrigin(StrEnum):
    AGENT = "agent"
    LEGACY_PACK = "legacy_pack"


class LearningObjective(BaseModel):
    goal: str
    skill_ids: list[str] = Field(default_factory=list)
    author: str | None = None
    updated_at: str = ""


class Learner(BaseModel):
    learner_id: str
    locale: str = "en"
    explanation_locale: str = "en"
    timezone: str = "America/Chicago"
    goals: list[str] = Field(default_factory=list)
    preferences: dict[str, Any] = Field(default_factory=dict)
    learning_objectives: list[LearningObjective] = Field(default_factory=list)
    created_at: str


class Skill(BaseModel):
    skill_id: str
    pack_id: str = ""
    title: str
    description: str
    track: str
    current_version: int = 1
    is_practical: bool = True
    difficulty: int = Field(default=2, ge=1, le=5)
    origin: ContentOrigin = ContentOrigin.LEGACY_PACK
    author: str | None = None
    created_at: str = ""
    updated_at: str = ""


class SkillPrerequisite(BaseModel):
    skill_id: str
    prerequisite_id: str
    author: str | None = None
    created_at: str = ""


class SkillVersion(BaseModel):
    skill_version_id: str
    skill_id: str
    version: int
    objectives: list[ObjectiveKind]
    prerequisite_ids: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    misconceptions: list[dict[str, str]] = Field(default_factory=list)
    content_hash: str


class Project(BaseModel):
    project_id: str
    root_alias: str
    root_path: str
    latest_snapshot_id: str | None = None
    created_at: str


class Snapshot(BaseModel):
    snapshot_id: str
    project_id: str
    root_alias: str
    commit_sha: str | None = None
    dirty_hash: str
    inventory_version: int = 1
    import_scope: dict[str, Any] = Field(default_factory=dict)
    file_count: int = 0
    excluded_count: int = 0
    created_at: str


class ProjectSkill(BaseModel):
    project_skill_id: str
    snapshot_id: str
    skill_id: str
    source_spans: list[dict[str, Any]] = Field(default_factory=list)
    relevance: float = Field(ge=0.0, le=1.0)
    hypothesis: str = ""
    approval_status: str = "proposed"  # proposed | approved | rejected


class ExerciseVersion(BaseModel):
    exercise_version_id: str
    exercise_id: str
    skill_id: str
    skill_version: int
    version: int = 1
    kind: ExerciseKind
    difficulty: int = Field(ge=1, le=5)
    expected_minutes: int = Field(ge=1, le=240)
    runner: str = "manual"
    verification_kind: VerificationKind = VerificationKind.VERIFIED_EXECUTION
    simulation_label: str | None = None
    prompt: str
    prompt_vi: str | None = None
    starter_code: str | None = None
    hints: dict[str, str] = Field(default_factory=dict)
    rubric: dict[str, Any] = Field(default_factory=dict)
    fixture_hash: str
    test_hash: str
    rubric_hash: str
    solution_ref: str | None = None
    quarantine_status: str = "validated"
    is_diagnostic: bool = False
    is_transfer: bool = False
    is_recall: bool = False
    origin: ContentOrigin = ContentOrigin.LEGACY_PACK
    author: str | None = None
    file_allowlist: list[str] = Field(default_factory=list)
    entry_command_template: str | None = None
    limits: dict[str, int] = Field(default_factory=dict)
    starter_files: dict[str, str] = Field(default_factory=dict)
    public_tests: list[str | dict[str, Any]] = Field(default_factory=list)
    protected_tests: list[str | dict[str, Any]] = Field(default_factory=list)
    reference_solution: dict[str, str] | None = None
    created_at: str = ""


class Session(BaseModel):
    session_id: str
    learner_id: str
    project_id: str | None = None
    budget_minutes: int
    stage: SessionStage = SessionStage.DIAGNOSE
    state: SessionState = SessionState.ACTIVE
    task_plan: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str
    updated_at: str
    completed_at: str | None = None
    agent_client: str | None = None
    context_summary: str = ""
    learning_objectives: list[LearningObjective] = Field(default_factory=list)


class Attempt(BaseModel):
    attempt_id: str
    session_id: str | None = None
    learner_id: str
    exercise_version_id: str
    skill_id: str
    mode: AssistanceMode
    is_assisted: bool = False
    highest_hint_level: HintLevel = HintLevel.H0
    hint_history: list[dict[str, Any]] = Field(default_factory=list)
    solution_revealed: bool = False
    state: AttemptState = AttemptState.CREATED
    draft_content: str = ""
    submission_content: str | None = None
    submission_files: dict[str, str] | None = None
    submission_hash: str | None = None
    self_attestation: SelfAttestation = SelfAttestation.UNKNOWN
    docs_policy: str = "none"
    assessment_kind: str = "practice"  # diagnostic | practice | delayed_review | interview
    created_at: str
    submitted_at: str | None = None
    updated_at: str


class Run(BaseModel):
    run_id: str
    attempt_id: str
    runner_identity: str
    image_digest: str | None = None
    fixture_version: str
    suite_version: str
    verification_kind: VerificationKind
    simulation_label: str | None = None
    outcome: RunOutcome
    exit_reason: str
    passed_tests: int = 0
    total_tests: int = 0
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    elapsed_ms: int = 0
    created_at: str
    test_author: str | None = None


class Grade(BaseModel):
    grade_id: str
    attempt_id: str
    rubric_version: str
    evidence: list[RubricItemResult] = Field(default_factory=list)
    result: str  # "pass" | "fail" | "provisional" | "pending" | "infra_error"
    correct: bool | None = None
    uncertainty: str = "low"  # "low" | "medium" | "high"
    disagreement_flag: bool = False
    provisional: bool = False
    feedback: str = ""
    model_opinion: str | None = None
    observed_facts: list[str] = Field(default_factory=list)
    supersedes_grade_id: str | None = None
    created_at: str
    evidence_source: VerificationKind = VerificationKind.MODEL_JUDGMENT


class LearningEvent(BaseModel):
    event_id: str
    learner_id: str
    event_type: str
    payload: dict[str, Any]
    schema_version: int = 1
    occurred_at: str
    sequence: int | None = None
    idempotency_key: str


class MasteryView(BaseModel):
    learner_id: str
    skill_id: str
    p: float
    p_before_last: float | None = None
    model_version: str
    policy_version: str
    policy_state: MasteryLabel = MasteryLabel.UNASSESSED
    evidence_ids: list[str] = Field(default_factory=list)
    independent_pass_count: int = 0
    distinct_passed_exercises: list[str] = Field(default_factory=list)
    practical_verified: bool = False
    first_streak_pass_at: str | None = None
    latest_streak_pass_at: str | None = None
    last_explanation: str = ""
    updated_at: str


class Review(BaseModel):
    review_id: str
    learner_id: str
    skill_id: str
    due_local_date: str  # YYYY-MM-DD in learner timezone
    due_utc: str
    timezone: str
    interval_index: int = 0
    state: ReviewState = ReviewState.SCHEDULED
    last_reviewed_at: str | None = None
    updated_at: str


class Decision(BaseModel):
    decision_id: str
    learner_id: str
    project_id: str
    snapshot_id: str
    ticket_id: str | None = None
    question: str
    chosen_option: str
    alternatives: list[str] = Field(default_factory=list)
    learner_rationale: str
    verification_links: list[str] = Field(default_factory=list)
    created_at: str


class Source(BaseModel):
    source_id: str
    origin: str  # URL or repo path
    source_kind: str  # "official_doc" | "repo_snapshot" | "pack_doc"
    title: str
    version_or_commit: str
    span: str = ""
    content_hash: str
    retrieval_status: str = "cached"  # cached | fetched | unavailable
    retrieved_at: str
    content: str = ""

