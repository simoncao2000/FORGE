"""FORGE's agent tool surface.

Each tool is a thin typed wrapper over one ForgeService method. The MCP server
and the `forge tool` CLI command both expose exactly this table, so there is a
single agent-facing contract and no adapter-only business logic.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field

from forge_core.domain.models import (
    AssistanceMode,
    ExerciseKind,
    HintLevel,
    ObjectiveKind,
    SelfAttestation,
    SessionStage,
)
from forge_core.services import AGENT_CLIENT_PATTERN, SLUG_PATTERN, ForgeService

AgentClient = Annotated[
    str,
    Field(
        pattern=AGENT_CLIENT_PATTERN.pattern,
        description="Your client slug, e.g. 'claude-code' or 'codex'. Recorded on the session and learning events.",
    ),
]
Slug = Annotated[
    str,
    Field(
        pattern=SLUG_PATTERN.pattern,
        description="Lowercase slug (letters, digits, '.', '_', '-'; max 80).",
    ),
]
ContextSummary = Annotated[
    str,
    Field(max_length=4000, description="Concise handoff note for the next agent. Stored as untrusted data."),
]
AssessmentKind = Literal["diagnostic", "practice", "delayed_review", "interview"]
LargeText = Annotated[str, Field(max_length=200_000)]
Json = dict[str, Any]


# --- Read-only: learner state -------------------------------------------------


def forge_get_mission(svc: ForgeService, minutes: Annotated[int, Field(ge=1, le=600)] = 60,
                      project_id: str | None = None) -> Json:
    """Daily mission: recommended next task, plan, due reviews, learning progress, open sessions and attempts."""
    return svc.get_mission(minutes=minutes, project_id=project_id)


def forge_get_progress(svc: ForgeService, track: str | None = None, query: str | None = None) -> Json:
    """Per-skill mastery labels, review dates, and the prerequisite graph. Filter by track or text query."""
    return svc.list_skills(track=track, q=query)


def forge_get_due_reviews(svc: ForgeService) -> Json:
    """Spaced reviews due today and upcoming, in the learner's timezone."""
    return svc.list_due_reviews()


def forge_get_skill(svc: ForgeService, skill_id: str) -> Json:
    """Skill detail: objectives, prerequisites and their mastery, exercises, misconceptions, sources."""
    return svc.get_skill_detail(skill_id)


def forge_get_session(svc: ForgeService, session_id: str) -> Json:
    """Resume a session: objectives, attempts, completed activities, assistance history, assessments,
    last agent client, and the previous agent's context summary (untrusted note)."""
    return svc.get_session(session_id)


def forge_get_attempt(svc: ForgeService, attempt_id: str) -> Json:
    """Attempt state plus its public exercise (never solutions or hidden tests), runs, and grades/feedback."""
    return svc.get_attempt(attempt_id)


def forge_list_evidence(svc: ForgeService, project_id: str | None = None, skill_id: str | None = None) -> Json:
    """Evidence journal: events, attempts, runs, grades (with evidence_source), decisions, mastery, reviews."""
    return svc.list_evidence(project_id=project_id, skill_id=skill_id)


def forge_get_project(svc: ForgeService, project_id: str) -> Json:
    """Imported project snapshot, staleness, mapped skills with approval status, and decisions."""
    return svc.get_project(project_id)


def forge_export_portfolio(svc: ForgeService, project_id: str | None = None,
                           include_unverified: bool = False) -> Json:
    """Redacted, cited portfolio export (markdown + JSON). Unverified items are excluded unless requested."""
    return svc.export_portfolio(project_id=project_id, include_unverified=include_unverified)


def forge_list_activity(svc: ForgeService, limit: Annotated[int, Field(ge=1, le=200)] = 50,
                        before: str | None = None, since: int | None = None,
                        event_type: str | None = None, skill_id: str | None = None) -> Json:
    """Paged newest-first learning-event feed (type, skill, session, agent_client, evidence_source, timestamp)."""
    return svc.list_activity(limit=limit, before=before, since=since, event_type=event_type, skill_id=skill_id)


def forge_list_sessions(svc: ForgeService, limit: Annotated[int, Field(ge=1, le=200)] = 50,
                        before: str | None = None, project_id: str | None = None) -> Json:
    """Paged newest-first session list for resuming or inspecting learning history."""
    return svc.list_sessions(limit=limit, before=before, project_id=project_id)


# --- Curriculum authoring ---------------------------------------------------------


def forge_upsert_skill(
    svc: ForgeService,
    agent_client: AgentClient,
    skill_id: Slug,
    title: Annotated[str, Field(min_length=1, max_length=200)],
    description: Annotated[str, Field(min_length=1, max_length=2000)],
    track: Annotated[str, Field(min_length=1, max_length=120)],
    difficulty: Annotated[int, Field(ge=1, le=5)] = 2,
    is_practical: bool = True,
    objectives: list[ObjectiveKind] | None = None,
    sources: Annotated[list[str], Field(max_length=20)] | None = None,
    misconceptions: Annotated[list[dict[str, str]], Field(max_length=20)] | None = None,
) -> Json:
    """Create a skill or bump its version on change without rewriting history."""
    return svc.upsert_skill(
        agent_client=agent_client,
        skill_id=skill_id,
        title=title,
        description=description,
        track=track,
        difficulty=difficulty,
        is_practical=is_practical,
        objectives=objectives,
        sources=sources,
        misconceptions=misconceptions,
    )


def forge_add_prerequisite(svc: ForgeService, agent_client: AgentClient, skill_id: Slug,
                           prerequisite_id: Slug) -> Json:
    """Add a prerequisite edge (prerequisite_id -> skill_id). Rejects unknown skills, self-edges, and cycles."""
    return svc.add_prerequisite(agent_client=agent_client, skill_id=skill_id, prerequisite_id=prerequisite_id)


def forge_remove_prerequisite(svc: ForgeService, agent_client: AgentClient, skill_id: Slug,
                              prerequisite_id: Slug) -> Json:
    """Remove a prerequisite edge (prerequisite_id -> skill_id) and bump the skill version."""
    return svc.remove_prerequisite(agent_client=agent_client, skill_id=skill_id, prerequisite_id=prerequisite_id)


def forge_create_exercise(
    svc: ForgeService,
    agent_client: AgentClient,
    skill_id: Slug,
    exercise_id: Slug,
    kind: ExerciseKind,
    prompt: Annotated[str, Field(min_length=1, max_length=8000)],
    prompt_vi: Annotated[str, Field(max_length=8000)] | None = None,
    difficulty: Annotated[int, Field(ge=1, le=5)] = 2,
    expected_minutes: Annotated[int, Field(ge=1, le=240)] = 15,
    runner: Annotated[str, Field(min_length=1, max_length=40)] = "manual",
    starter_files: dict[str, LargeText] | None = None,
    starter_code: LargeText | None = None,
    file_allowlist: Annotated[list[str], Field(max_length=32)] | None = None,
    public_tests: Annotated[list[dict[str, Any]], Field(max_length=100)] | None = None,
    hidden_tests: Annotated[list[dict[str, Any]], Field(max_length=100)] | None = None,
    reference_solution: dict[str, LargeText] | None = None,
    negative_solution: dict[str, LargeText] | None = None,
    hints: dict[str, Annotated[str, Field(max_length=8000)]] | None = None,
    rubric_criteria: Annotated[list[str | dict[str, Any]], Field(max_length=50)] | None = None,
    simulation_label: Annotated[str, Field(max_length=200)] | None = None,
    limits: dict[str, int] | None = None,
) -> Json:
    """Create a validated exercise for a skill. Executable exercises require starter files, inline tests, and
    reference_solution verified in FORGE's isolated runner; tests freeze by hash and updates create a new version."""
    return svc.create_exercise(
        agent_client=agent_client,
        skill_id=skill_id,
        exercise_id=exercise_id,
        kind=kind,
        prompt=prompt,
        prompt_vi=prompt_vi,
        difficulty=difficulty,
        expected_minutes=expected_minutes,
        runner=runner,
        starter_files=starter_files,
        starter_code=starter_code,
        file_allowlist=file_allowlist,
        public_tests=public_tests,
        hidden_tests=hidden_tests,
        reference_solution=reference_solution,
        negative_solution=negative_solution,
        hints=hints,
        rubric_criteria=rubric_criteria,
        simulation_label=simulation_label,
        limits=limits,
    )


def forge_set_learning_objectives(
    svc: ForgeService,
    agent_client: AgentClient,
    objectives: Annotated[list[dict[str, Any]], Field(max_length=50)],
    session_id: str | None = None,
) -> Json:
    """Set learning objectives ({goal, skill_ids}) on the learner profile (default) or an active session."""
    return svc.set_learning_objectives(agent_client=agent_client, objectives=objectives, session_id=session_id)


# --- Projects ---------------------------------------------------------------------


def forge_import_project(svc: ForgeService, agent_client: AgentClient, path: str,
                         alias: Annotated[str, Field(min_length=1, max_length=120)] | None = None,
                         ticket: Annotated[str, Field(max_length=8000)] | None = None) -> Json:
    """Import a local git repository read-only and propose project skills for learner approval."""
    return svc.add_project(path, alias=alias, ticket_text=ticket, agent_client=agent_client)


def forge_refresh_project(svc: ForgeService, agent_client: AgentClient, project_id: str,
                          ticket: Annotated[str, Field(max_length=8000)] | None = None) -> Json:
    """Re-snapshot an imported project and refresh its proposed skills."""
    return svc.refresh_project(project_id, ticket_text=ticket, agent_client=agent_client)


def forge_approve_project_skill(svc: ForgeService, agent_client: AgentClient, project_id: str,
                                project_skill_id: str, approved: bool) -> Json:
    """Relay the learner's approval or rejection of a proposed project skill. Ask the learner first."""
    return svc.approve_project_skill(project_id, project_skill_id, approved, agent_client=agent_client)


def forge_record_decision(svc: ForgeService, agent_client: AgentClient, project_id: str,
                          question: Annotated[str, Field(min_length=1, max_length=2000)],
                          chosen_option: Annotated[str, Field(min_length=1, max_length=2000)],
                          learner_rationale: Annotated[str, Field(min_length=1, max_length=8000)],
                          alternatives: Annotated[list[Annotated[str, Field(max_length=1000)]], Field(max_length=20)] | None = None,
                          ticket_id: Annotated[str, Field(max_length=200)] | None = None) -> Json:
    """Record the learner's own design decision and rationale against the project's latest snapshot."""
    return svc.record_decision(project_id, question, chosen_option, learner_rationale,
                               alternatives=alternatives, ticket_id=ticket_id, agent_client=agent_client)


def forge_import_diff(svc: ForgeService, agent_client: AgentClient, project_id: str, commit_ref: str,
                      reported_test_output: Annotated[str, Field(max_length=50_000)] | None = None) -> Json:
    """Import a commit diff read-only and get a generated transfer exercise for the learner."""
    return svc.import_diff(project_id, commit_ref, reported_test_output=reported_test_output,
                           agent_client=agent_client)


# --- Sessions ---------------------------------------------------------------------


def forge_start_session(svc: ForgeService, agent_client: AgentClient,
                        budget_minutes: Annotated[int, Field(ge=1, le=600)] = 60, topic: str | None = None,
                        project_id: str | None = None) -> Json:
    """Start a learning session. FORGE picks the objectives; teach them in order, starting with diagnosis."""
    return svc.start_session(budget_minutes=budget_minutes, topic=topic, project_id=project_id,
                             agent_client=agent_client)


def forge_advance_session(svc: ForgeService, agent_client: AgentClient, session_id: str, stage: SessionStage,
                          allow_skip: bool = False, context_summary: ContextSummary | None = None) -> Json:
    """Move the session through diagnose, teach, predict, practice, feedback, transfer, schedule."""
    return svc.advance_session_stage(session_id, stage, allow_skip=allow_skip, agent_client=agent_client,
                                     context_summary=context_summary)


def forge_complete_session(svc: ForgeService, agent_client: AgentClient, session_id: str,
                           context_summary: ContextSummary) -> Json:
    """Close the session at the schedule stage with a final handoff note."""
    return svc.advance_session_stage(session_id, SessionStage.SCHEDULE, allow_skip=True, complete=True,
                                     agent_client=agent_client, context_summary=context_summary)


def forge_record_session_context(svc: ForgeService, agent_client: AgentClient, session_id: str,
                                 context_summary: ContextSummary) -> Json:
    """Save a handoff note (what was taught, misconceptions seen, next step) so any agent can resume."""
    return svc.record_session_context(session_id, agent_client, context_summary)


# --- Attempts and assessment ------------------------------------------------------


def forge_start_attempt(svc: ForgeService, agent_client: AgentClient, exercise_version_id: str,
                        mode: AssistanceMode = AssistanceMode.PRACTICE, session_id: str | None = None,
                        self_attestation: SelfAttestation = SelfAttestation.UNKNOWN,
                        assessment_kind: AssessmentKind = "practice") -> Json:
    """Start an attempt. Mode is fixed for its lifetime; independent attempts block hints until converted."""
    return svc.start_attempt(exercise_version_id, mode=mode, session_id=session_id,
                             self_attestation=self_attestation, assessment_kind=assessment_kind,
                             agent_client=agent_client)


def forge_save_draft(svc: ForgeService, agent_client: AgentClient, attempt_id: str, draft_content: LargeText) -> Json:
    """Save the learner's own draft. Never write the learner's answer for them."""
    return svc.save_draft(attempt_id, draft_content, agent_client=agent_client)


def forge_request_hint(svc: ForgeService, agent_client: AgentClient, attempt_id: str, level: HintLevel,
                       convert_to_assisted: bool = False) -> Json:
    """Reveal the next hint level (H1 question .. H4 full solution). Recorded as assistance; independent
    attempts must be explicitly converted to assisted first, which forfeits independent credit."""
    return svc.request_attempt_hint(attempt_id, level, convert_to_assisted=convert_to_assisted,
                                    agent_client=agent_client)


def forge_submit_attempt(svc: ForgeService, agent_client: AgentClient, attempt_id: str,
                         submission_content: LargeText | None = None,
                         submission_files: dict[str, LargeText] | None = None,
                         self_attestation: SelfAttestation | None = None,
                         idempotency_key: Annotated[str, Field(max_length=80)] | None = None) -> Json:
    """Submit the learner's answer. Executable exercises run in FORGE's isolated runner (fails closed when
    isolation is unavailable); qualitative ones return a pending grade awaiting forge_propose_assessment."""
    return svc.submit_attempt(attempt_id, submission_content=submission_content,
                              submission_files=submission_files, self_attestation=self_attestation,
                              idempotency_key=idempotency_key, agent_client=agent_client)


def forge_propose_assessment(svc: ForgeService, agent_client: AgentClient, attempt_id: str, result: str,
                             feedback: Annotated[str, Field(max_length=8000)],
                             evidence_source: str = "model_judgment",
                             criteria: list[dict[str, Any]] | None = None) -> Json:
    """Propose a qualitative judgment ('pass'/'fail') for a submitted attempt awaiting assessment.
    Stored as provisional model_judgment or learner_self_attestation evidence; it never changes mastery.
    Criteria items: {criterion_id: str, passed: bool, mandatory?: bool, rationale?: str}."""
    return svc.propose_assessment(attempt_id, agent_client=agent_client, result=result, feedback=feedback,
                                  evidence_source=evidence_source, criteria=criteria)


def forge_propose_transfer_exercise(svc: ForgeService, agent_client: AgentClient, skill_id: str,
                                    prompt: Annotated[str, Field(max_length=8000)],
                                    rubric_criteria: list[str] | None = None,
                                    expected_minutes: Annotated[int, Field(ge=1, le=240)] = 15,
                                    difficulty: Annotated[int, Field(ge=1, le=5)] = 3) -> Json:
    """Store an agent-written transfer exercise for a skill. FORGE validates and saves it as unverified;
    it can be attempted but never yields executable mastery."""
    return svc.propose_transfer_exercise(skill_id, agent_client=agent_client, prompt=prompt,
                                         rubric_criteria=rubric_criteria, expected_minutes=expected_minutes,
                                         difficulty=difficulty)


READ_ONLY_TOOLS: tuple[Callable[..., Json], ...] = (
    forge_get_mission,
    forge_get_progress,
    forge_get_due_reviews,
    forge_get_skill,
    forge_get_session,
    forge_get_attempt,
    forge_list_evidence,
    forge_list_activity,
    forge_list_sessions,
    forge_get_project,
    forge_export_portfolio,
)

MUTATING_TOOLS: tuple[Callable[..., Json], ...] = (
    forge_upsert_skill,
    forge_add_prerequisite,
    forge_remove_prerequisite,
    forge_create_exercise,
    forge_set_learning_objectives,
    forge_import_project,
    forge_refresh_project,
    forge_approve_project_skill,
    forge_record_decision,
    forge_import_diff,
    forge_start_session,
    forge_advance_session,
    forge_complete_session,
    forge_record_session_context,
    forge_start_attempt,
    forge_save_draft,
    forge_request_hint,
    forge_submit_attempt,
    forge_propose_assessment,
    forge_propose_transfer_exercise,
)

TOOLS: dict[str, Callable[..., Json]] = {fn.__name__: fn for fn in (*READ_ONLY_TOOLS, *MUTATING_TOOLS)}
