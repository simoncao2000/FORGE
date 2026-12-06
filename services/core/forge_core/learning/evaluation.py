"""Descriptive learning effectiveness evaluation metrics (SPEC Section 14)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from statistics import median

from pydantic import BaseModel, Field

from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    ExerciseKind,
    ExerciseVersion,
    Grade,
    HintLevel,
    SelfAttestation,
)
from forge_core.learning.scheduler import utc

DEFAULT_LIMITATIONS = (
    "Descriptive single-learner metrics only; no causal learning gains are claimed. "
    "Observed changes may reflect repeated practice, task difficulty differences, or self-selection. "
    "Self-reported confidence is tracked separately from measured execution and rubric evidence."
)


class MetricRate(BaseModel):
    rate: float | None = None
    numerator: int = 0
    sample_size: int = 0


class SkillEvaluationSummary(BaseModel):
    skill_id: str
    content_versions: list[int] = Field(default_factory=list)
    total_attempts: int = 0
    independent_pass_rate: MetricRate = Field(default_factory=MetricRate)
    hint_dependence: MetricRate = Field(default_factory=MetricRate)
    delayed_recall: MetricRate = Field(default_factory=MetricRate)
    novel_transfer_pass_rate: MetricRate = Field(default_factory=MetricRate)


class LearningEvaluationReport(BaseModel):
    total_attempts: int = 0
    graded_attempts: int = 0
    content_versions: dict[str, list[int]] = Field(default_factory=dict)
    baseline_diagnostic: MetricRate = Field(default_factory=MetricRate)
    followup_diagnostic: MetricRate = Field(default_factory=MetricRate)
    independent_pass_rate: MetricRate = Field(default_factory=MetricRate)
    hint_dependence: MetricRate = Field(default_factory=MetricRate)
    delayed_recall: MetricRate = Field(default_factory=MetricRate)
    novel_transfer_pass_rate: MetricRate = Field(default_factory=MetricRate)
    median_time_to_correct_debug_seconds: float | None = None
    debug_sample_size: int = 0
    by_skill: dict[str, SkillEvaluationSummary] = Field(default_factory=dict)
    self_reported_confidence: dict[str, float] | None = None
    missing_observations: list[str] = Field(default_factory=list)
    limitations: str = DEFAULT_LIMITATIONS


def _rate(numerator: int, sample_size: int) -> MetricRate:
    if sample_size == 0:
        return MetricRate(rate=None, numerator=0, sample_size=0)
    return MetricRate(rate=numerator / sample_size, numerator=numerator, sample_size=sample_size)


def _resolve_effective_grades(grades: Mapping[str, Grade] | Iterable[Grade]) -> dict[str, Grade]:
    if isinstance(grades, Mapping):
        raw = list(grades.values())
    else:
        raw = list(grades)
    superseded = {g.supersedes_grade_id for g in raw if g.supersedes_grade_id}
    effective: dict[str, Grade] = {}
    for grade in raw:
        if grade.grade_id in superseded:
            continue
        effective[grade.attempt_id] = grade
    return effective


def _is_assisted(attempt: Attempt) -> bool:
    return (
        attempt.is_assisted
        or attempt.solution_revealed
        or attempt.highest_hint_level != HintLevel.H0
        or attempt.mode in (AssistanceMode.TUTOR, AssistanceMode.BUILD)
    )


def _is_independent_binary(attempt: Attempt, grade: Grade | None) -> bool:
    if grade is None:
        return False
    if attempt.state in (AttemptState.ABANDONED, AttemptState.EVALUATION_FAILED):
        return False
    if _is_assisted(attempt):
        return False
    if attempt.self_attestation not in (SelfAttestation.INDEPENDENT, SelfAttestation.DOCS_ONLY):
        return False
    if grade.result not in ("pass", "fail") or grade.correct is None:
        return False
    if grade.provisional or grade.disagreement_flag or grade.uncertainty != "low":
        return False
    return True


def evaluate_learning_effectiveness(
    attempts: Iterable[Attempt],
    grades: Mapping[str, Grade] | Iterable[Grade],
    exercises_by_id: Mapping[str, ExerciseVersion],
    *,
    self_reported_confidence: Mapping[str, float] | None = None,
) -> LearningEvaluationReport:
    """Compute Section 14 descriptive learning metrics without causal claims."""
    ordered_attempts = sorted(attempts, key=lambda a: (a.created_at, a.attempt_id))
    effective_grades = _resolve_effective_grades(grades)

    versions_by_skill: dict[str, set[int]] = {}
    attempts_by_skill: dict[str, list[Attempt]] = {}
    for attempt in ordered_attempts:
        attempts_by_skill.setdefault(attempt.skill_id, []).append(attempt)
        exercise = exercises_by_id.get(attempt.exercise_version_id)
        if exercise is not None:
            versions_by_skill.setdefault(attempt.skill_id, set()).add(exercise.skill_version)

    graded_count = 0
    ind_num = ind_den = 0
    hint_num = hint_den = 0
    recall_num = recall_den = 0
    transfer_num = transfer_den = 0
    base_diag_num = base_diag_den = 0
    follow_diag_num = follow_diag_den = 0
    debug_durations: list[float] = []
    by_skill: dict[str, SkillEvaluationSummary] = {}

    for skill_id in sorted(attempts_by_skill):
        skill_attempts = attempts_by_skill[skill_id]
        s_ind_num = s_ind_den = 0
        s_hint_num = s_hint_den = 0
        s_recall_num = s_recall_den = 0
        s_transfer_num = s_transfer_den = 0

        # Track baseline vs follow-up diagnostics only across distinct items on the same skill_version.
        baseline_diag_by_version: dict[int | None, str] = {}

        for attempt in skill_attempts:
            grade = effective_grades.get(attempt.attempt_id)
            exercise = exercises_by_id.get(attempt.exercise_version_id)
            if grade is not None and grade.result != "infra_error":
                graded_count += 1

            if attempt.state not in (AttemptState.ABANDONED, AttemptState.EVALUATION_FAILED) and (
                grade is None or grade.result != "infra_error"
            ):
                if grade is not None or attempt.submitted_at is not None:
                    hint_den += 1
                    s_hint_den += 1
                    if _is_assisted(attempt):
                        hint_num += 1
                        s_hint_num += 1

            if not _is_independent_binary(attempt, grade):
                continue
            assert grade is not None
            passed = bool(grade.correct)

            ind_den += 1
            s_ind_den += 1
            if passed:
                ind_num += 1
                s_ind_num += 1

            is_diag = attempt.assessment_kind == "diagnostic" or (
                exercise is not None and (exercise.is_diagnostic or exercise.kind == ExerciseKind.DIAGNOSTIC)
            )
            if is_diag:
                sver = exercise.skill_version if exercise is not None else None
                first_ev = baseline_diag_by_version.get(sver)
                if first_ev is None:
                    baseline_diag_by_version[sver] = attempt.exercise_version_id
                    base_diag_den += 1
                    if passed:
                        base_diag_num += 1
                elif attempt.exercise_version_id != first_ev:
                    follow_diag_den += 1
                    if passed:
                        follow_diag_num += 1

            is_recall = attempt.assessment_kind == "delayed_review" or (
                exercise is not None and (exercise.is_recall or exercise.kind == ExerciseKind.RECALL)
            )
            if is_recall:
                recall_den += 1
                s_recall_den += 1
                if passed:
                    recall_num += 1
                    s_recall_num += 1

            is_transfer = exercise is not None and (
                exercise.is_transfer or exercise.kind == ExerciseKind.TRANSFER
            )
            if is_transfer:
                transfer_den += 1
                s_transfer_den += 1
                if passed:
                    transfer_num += 1
                    s_transfer_num += 1

            is_debug = exercise is not None and exercise.kind == ExerciseKind.DEBUGGING
            if is_debug and passed and attempt.submitted_at:
                elapsed = (utc(attempt.submitted_at) - utc(attempt.created_at)).total_seconds()
                if elapsed >= 0:
                    debug_durations.append(elapsed)

        by_skill[skill_id] = SkillEvaluationSummary(
            skill_id=skill_id,
            content_versions=sorted(versions_by_skill.get(skill_id, set())),
            total_attempts=len(skill_attempts),
            independent_pass_rate=_rate(s_ind_num, s_ind_den),
            hint_dependence=_rate(s_hint_num, s_hint_den),
            delayed_recall=_rate(s_recall_num, s_recall_den),
            novel_transfer_pass_rate=_rate(s_transfer_num, s_transfer_den),
        )

    baseline_metric = _rate(base_diag_num, base_diag_den)
    followup_metric = _rate(follow_diag_num, follow_diag_den)
    ind_metric = _rate(ind_num, ind_den)
    hint_metric = _rate(hint_num, hint_den)
    recall_metric = _rate(recall_num, recall_den)
    transfer_metric = _rate(transfer_num, transfer_den)
    median_debug = median(debug_durations) if debug_durations else None

    missing: list[str] = []
    for name, metric in (
        ("baseline_diagnostic", baseline_metric),
        ("followup_diagnostic", followup_metric),
        ("independent_pass_rate", ind_metric),
        ("hint_dependence", hint_metric),
        ("delayed_recall", recall_metric),
        ("novel_transfer_pass_rate", transfer_metric),
    ):
        if metric.sample_size == 0:
            missing.append(name)
    if not debug_durations:
        missing.append("time_to_correct_debug")

    return LearningEvaluationReport(
        total_attempts=len(ordered_attempts),
        graded_attempts=graded_count,
        content_versions={sid: sorted(vers) for sid, vers in sorted(versions_by_skill.items())},
        baseline_diagnostic=baseline_metric,
        followup_diagnostic=followup_metric,
        independent_pass_rate=ind_metric,
        hint_dependence=hint_metric,
        delayed_recall=recall_metric,
        novel_transfer_pass_rate=transfer_metric,
        median_time_to_correct_debug_seconds=median_debug,
        debug_sample_size=len(debug_durations),
        by_skill=by_skill,
        self_reported_confidence=dict(self_reported_confidence) if self_reported_confidence is not None else None,
        missing_observations=missing,
        limitations=DEFAULT_LIMITATIONS,
    )
