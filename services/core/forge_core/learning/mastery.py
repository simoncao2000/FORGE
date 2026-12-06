"""Pure deterministic event replay reducer and independent mastery policy gate."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from forge_core.config import ForgeConfig
from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    BKTParams,
    DomainEvent,
    ExerciseKind,
    ExerciseVersion,
    Grade,
    HintLevel,
    LearningEvent,
    MasteryLabel,
    MasteryView,
    Review,
    ReviewState,
    RubricItemResult,
    SelfAttestation,
    Skill,
    VerificationKind,
)
from forge_core.domain.models import HINT_ORDER
from forge_core.errors import ValidationError
from forge_core.learning.bkt import MODEL_VERSION, LearnerModel, is_bkt_eligible
from forge_core.learning.scheduler import _zone, review_date, schedule_review, utc

_PRACTICAL_KINDS = {ExerciseKind.IMPLEMENTATION, ExerciseKind.DEBUGGING, ExerciseKind.TRANSFER}


@dataclass
class _SkillProgress:
    learner_id: str
    skill_id: str
    p: float
    p_before_last: float | None = None
    policy_state: MasteryLabel = MasteryLabel.UNASSESSED
    evidence_ids: list[str] = field(default_factory=list)
    independent_pass_count: int = 0
    distinct_passed_exercises: list[str] = field(default_factory=list)
    practical_verified: bool = False
    first_streak_pass_at: str | None = None
    latest_streak_pass_at: str | None = None
    unresolved_mandatory_failures: set[str] = field(default_factory=set)
    last_explanation: str = ""
    updated_at: str = ""


@dataclass
class _LearnerState:
    attempts: dict[str, Attempt] = field(default_factory=dict)
    attempt_projects: dict[str, str | None] = field(default_factory=dict)
    run_verification_kind: dict[str, VerificationKind] = field(default_factory=dict)
    prior_graded_exercises: set[str] = field(default_factory=set)
    revealed_exercises: set[str] = field(default_factory=set)
    skills: dict[str, _SkillProgress] = field(default_factory=dict)
    reviews: dict[str, Review] = field(default_factory=dict)


def _event_type_name(event: LearningEvent | DomainEvent) -> str:
    value = event.event_type
    return value.value if hasattr(value, "value") else str(value)


def _ordered_deduped_events(events: Iterable[LearningEvent | DomainEvent]) -> list[LearningEvent | DomainEvent]:
    items = list(events)
    if items and all(getattr(item, "sequence", None) is not None for item in items):
        items.sort(key=lambda item: item.sequence)  # type: ignore[arg-type,return-value]
    deduped: list[LearningEvent | DomainEvent] = []
    seen_keys: set[str] = set()
    for item in items:
        key = item.idempotency_key
        if key:
            if key in seen_keys:
                continue
            seen_keys.add(key)
        deduped.append(item)
    return deduped


def _parse_grade(payload: Mapping[str, object], occurred_at: str) -> Grade:
    raw = payload.get("grade") if isinstance(payload.get("grade"), Mapping) else payload
    data = dict(raw)
    data.setdefault("rubric_version", "1")
    data.setdefault("created_at", occurred_at)
    if "correct" not in data and data.get("result") in ("pass", "fail"):
        data["correct"] = data["result"] == "pass"
    evidence_raw = data.get("evidence", [])
    if isinstance(evidence_raw, list):
        data["evidence"] = [
            item if isinstance(item, RubricItemResult) else RubricItemResult.model_validate(item)
            for item in evidence_raw
        ]
    return Grade.model_validate(data)


def _superseded_resolution(
    events: list[LearningEvent | DomainEvent],
) -> tuple[set[str], dict[str, LearningEvent | DomainEvent], set[str], set[tuple[str, str]]]:
    """Identify superseded grade IDs and explicit ReviewCompleted markers across the stream."""
    superseded_ids: set[str] = set()
    grade_events_by_id: dict[str, LearningEvent | DomainEvent] = {}
    grade_ids_by_attempt: dict[str, list[str]] = {}
    explicit_supersedes: list[tuple[str, str | None]] = []
    review_completed_attempts: set[str] = set()
    review_completed_skills: set[tuple[str, str]] = set()

    for event in events:
        etype = _event_type_name(event)
        payload = event.payload
        if etype == "GradeAccepted":
            grade = _parse_grade(payload, event.occurred_at)
            grade_events_by_id[grade.grade_id] = event
            grade_ids_by_attempt.setdefault(grade.attempt_id, []).append(grade.grade_id)
            if grade.supersedes_grade_id:
                superseded_ids.add(grade.supersedes_grade_id)
                explicit_supersedes.append((grade.supersedes_grade_id, grade.grade_id))
        elif etype == "GradeSuperseded":
            target = payload.get("grade_id") or payload.get("superseded_grade_id") or payload.get("supersedes_grade_id")
            replacement = payload.get("superseded_by_grade_id") or payload.get("new_grade_id")
            if isinstance(target, str) and target:
                superseded_ids.add(target)
                explicit_supersedes.append((target, replacement if isinstance(replacement, str) else None))
        elif etype == "ReviewCompleted":
            attempt_id = payload.get("attempt_id")
            if isinstance(attempt_id, str) and attempt_id:
                review_completed_attempts.add(attempt_id)
            skill_id = payload.get("skill_id")
            if isinstance(skill_id, str) and skill_id:
                review_completed_skills.add((event.learner_id, skill_id))
        elif etype == "DataDeleted" and (
            payload.get("delete_all") or str(payload.get("scope", "")).lower() in ("", "learner", "all")
        ):
            for gid, gev in list(grade_events_by_id.items()):
                if gev.learner_id == event.learner_id:
                    grade_events_by_id.pop(gid, None)
                    g_obj = _parse_grade(gev.payload, gev.occurred_at)
                    grade_ids_by_attempt.pop(g_obj.attempt_id, None)

    # If an attempt received multiple GradeAccepted events without explicit GradeSuperseded,
    # treat only the last grade for that attempt as effective.
    for gids in grade_ids_by_attempt.values():
        active = [gid for gid in gids if gid not in superseded_ids]
        for stale in active[:-1]:
            superseded_ids.add(stale)

    # Map original grade slot -> final effective grade event on same attempt when regraded,
    # so regrading an older attempt preserves chronological attempt ordering.
    replacement_at_slot: dict[str, LearningEvent | DomainEvent] = {}
    for gids in grade_ids_by_attempt.values():
        active = [gid for gid in gids if gid not in superseded_ids]
        if active and gids[0] in superseded_ids:
            final_gid = active[-1]
            replacement_at_slot[gids[0]] = grade_events_by_id[final_gid]

    return superseded_ids, replacement_at_slot, review_completed_attempts, review_completed_skills


def _evaluate_policy_state(
    prog: _SkillProgress,
    *,
    skill: Skill | None,
    config: ForgeConfig,
) -> MasteryLabel:
    if not prog.evidence_ids:
        return MasteryLabel.UNASSESSED
    learning = config.learning
    is_practical = skill.is_practical if skill is not None else True
    has_distinct = prog.independent_pass_count >= 2 and len(prog.distinct_passed_exercises) >= 2
    practical_ok = (not is_practical) or prog.practical_verified
    delayed_ok = True
    if learning.require_delayed_transfer:
        if prog.first_streak_pass_at is None or prog.latest_streak_pass_at is None:
            delayed_ok = False
        else:
            elapsed = (utc(prog.latest_streak_pass_at) - utc(prog.first_streak_pass_at)).total_seconds()
            delayed_ok = elapsed >= learning.delayed_hours * 3600
    if (
        prog.p >= learning.mastery_threshold
        and has_distinct
        and practical_ok
        and delayed_ok
        and not prog.unresolved_mandatory_failures
    ):
        return MasteryLabel.INDEPENDENTLY_DEMONSTRATED
    if prog.p >= 0.50 and prog.independent_pass_count >= 1:
        return MasteryLabel.PRACTICING
    return MasteryLabel.EMERGING


def _is_practical_pass(
    exercise: ExerciseVersion | None,
    run_verification_kind: VerificationKind | None,
) -> bool:
    if exercise is None:
        return False
    if exercise.verification_kind == VerificationKind.MANUAL_UNVERIFIED:
        return False
    if run_verification_kind == VerificationKind.MANUAL_UNVERIFIED:
        return False
    return exercise.kind in _PRACTICAL_KINDS or exercise.is_transfer


def _apply_data_deleted(state: _LearnerState, payload: Mapping[str, object]) -> None:
    scope = str(payload.get("scope", "")).lower()
    if payload.get("delete_all") or scope in ("", "learner", "all"):
        state.attempts.clear()
        state.attempt_projects.clear()
        state.run_verification_kind.clear()
        state.prior_graded_exercises.clear()
        state.revealed_exercises.clear()
        state.skills.clear()
        state.reviews.clear()
        return
    if scope == "skill" and payload.get("skill_id"):
        sid = str(payload["skill_id"])
        removed_attempts = {aid for aid, att in state.attempts.items() if att.skill_id == sid}
        for aid in removed_attempts:
            att = state.attempts.pop(aid)
            state.attempt_projects.pop(aid, None)
            state.run_verification_kind.pop(aid, None)
            state.prior_graded_exercises.discard(att.exercise_version_id)
            state.revealed_exercises.discard(att.exercise_version_id)
        state.skills.pop(sid, None)
        state.reviews.pop(sid, None)
    elif scope == "attempt" and payload.get("attempt_id"):
        aid = str(payload["attempt_id"])
        att = state.attempts.pop(aid, None)
        state.attempt_projects.pop(aid, None)
        state.run_verification_kind.pop(aid, None)
        if att is not None:
            state.prior_graded_exercises.discard(att.exercise_version_id)
    elif scope == "project" and payload.get("project_id"):
        pid = str(payload["project_id"])
        removed_attempts = {aid for aid, proj in state.attempt_projects.items() if proj == pid}
        for aid in removed_attempts:
            att = state.attempts.pop(aid, None)
            state.attempt_projects.pop(aid, None)
            state.run_verification_kind.pop(aid, None)
            if att is not None:
                state.prior_graded_exercises.discard(att.exercise_version_id)


def effective_display_label(
    mastery_view: MasteryView | None,
    review: Review | None,
    learner_today: date | datetime | str,
    *,
    timezone: str | None = None,
) -> MasteryLabel:
    """Return REVIEW_DUE when a review is due regardless of p; otherwise the mastery policy label."""
    if isinstance(learner_today, datetime):
        today = learner_today.date()
    elif isinstance(learner_today, str):
        today = date.fromisoformat(learner_today)
    else:
        today = learner_today

    if review is not None and review.state != ReviewState.COMPLETED:
        due = review_date(review, timezone) if timezone is not None else date.fromisoformat(review.due_local_date)
        if due <= today:
            return MasteryLabel.REVIEW_DUE
    if mastery_view is None:
        return MasteryLabel.UNASSESSED
    return mastery_view.policy_state


def replay_learning_state(
    events: Iterable[LearningEvent | DomainEvent],
    config: ForgeConfig | None = None,
    exercises_by_id: Mapping[str, ExerciseVersion] | None = None,
    skills_by_id: Mapping[str, Skill] | None = None,
    now_utc: str | datetime | None = None,
) -> tuple[list[MasteryView], list[Review]]:
    """Deterministically reduce domain events into derived MasteryView and Review records."""
    cfg = config or ForgeConfig()
    exercises = exercises_by_id or {}
    skills = skills_by_id or {}
    bkt_cfg = cfg.learning.bkt
    bkt_params = BKTParams(p0=bkt_cfg.initial, T=bkt_cfg.transition, G=bkt_cfg.guess, S=bkt_cfg.slip)
    policy_version = cfg.policy_version()
    default_tz = cfg.learner.timezone
    now_dt = utc(now_utc) if now_utc is not None else datetime.now(UTC)

    ordered = _ordered_deduped_events(events)
    superseded_ids, replacement_at_slot, review_completed_attempts, review_completed_skills = _superseded_resolution(
        ordered
    )
    replaced_targets = {ev.payload.get("grade_id") or getattr(_parse_grade(ev.payload, ev.occurred_at), "grade_id", "")
                        for ev in replacement_at_slot.values()}

    learners: dict[str, _LearnerState] = {}

    def _get_learner(learner_id: str) -> _LearnerState:
        return learners.setdefault(learner_id, _LearnerState())

    def _get_skill(lstate: _LearnerState, learner_id: str, skill_id: str, occurred_at: str) -> _SkillProgress:
        prog = lstate.skills.get(skill_id)
        if prog is None:
            prog = _SkillProgress(
                learner_id=learner_id,
                skill_id=skill_id,
                p=bkt_params.p0,
                updated_at=occurred_at,
            )
            lstate.skills[skill_id] = prog
        return prog

    def _apply_effective_grade(
        lstate: _LearnerState,
        learner_id: str,
        grade: Grade,
        occurred_at: str,
        *,
        attempt_override_ts: str | None = None,
    ) -> None:
        attempt = lstate.attempts.get(grade.attempt_id)
        if attempt is None:
            raise ValidationError(f"Grade '{grade.grade_id}' references unknown attempt '{grade.attempt_id}'.")

        if grade.result == "infra_error":
            lstate.attempts[attempt.attempt_id] = attempt.model_copy(
                update={"state": AttemptState.EVALUATION_FAILED, "updated_at": occurred_at}
            )
            prog = _get_skill(lstate, learner_id, attempt.skill_id, occurred_at)
            prog.last_explanation = "Evaluation infrastructure error; mastery estimate unchanged."
            prog.updated_at = occurred_at
            return

        lstate.attempts[attempt.attempt_id] = attempt.model_copy(
            update={"state": AttemptState.GRADED, "updated_at": occurred_at}
        )
        prog = _get_skill(lstate, learner_id, attempt.skill_id, occurred_at)
        prog.updated_at = occurred_at
        exercise = exercises.get(attempt.exercise_version_id)
        skill = skills.get(attempt.skill_id)

        eligible, reason = is_bkt_eligible(
            attempt,
            grade,
            prior_graded_exercises=lstate.prior_graded_exercises,
            revealed_exercises=lstate.revealed_exercises,
        )
        failed_mandatory = {item.criterion_id for item in grade.evidence if item.mandatory and not item.passed}
        passed_mandatory = {item.criterion_id for item in grade.evidence if item.mandatory and item.passed}

        if eligible:
            lstate.prior_graded_exercises.add(attempt.exercise_version_id)
            old_p = prog.p
            _, new_p, explanation = LearnerModel.update(
                old_p,
                bool(grade.correct),
                params=bkt_params,
                assessment_kind=attempt.assessment_kind,
            )
            prog.p_before_last = old_p
            prog.p = new_p
            prog.last_explanation = explanation
            if grade.grade_id not in prog.evidence_ids:
                prog.evidence_ids.append(grade.grade_id)

            if grade.correct:
                prog.unresolved_mandatory_failures -= passed_mandatory
                prog.independent_pass_count += 1
                if attempt.exercise_version_id not in prog.distinct_passed_exercises:
                    prog.distinct_passed_exercises.append(attempt.exercise_version_id)
                if _is_practical_pass(exercise, lstate.run_verification_kind.get(attempt.attempt_id)):
                    prog.practical_verified = True
                evidence_ts = attempt.submitted_at or attempt_override_ts or occurred_at
                if prog.first_streak_pass_at is None or utc(evidence_ts) < utc(prog.first_streak_pass_at):
                    prog.first_streak_pass_at = evidence_ts
                if prog.latest_streak_pass_at is None or utc(evidence_ts) > utc(prog.latest_streak_pass_at):
                    prog.latest_streak_pass_at = evidence_ts
            else:
                prog.independent_pass_count = 0
                prog.distinct_passed_exercises.clear()
                prog.practical_verified = False
                prog.first_streak_pass_at = None
                prog.latest_streak_pass_at = None
                prog.unresolved_mandatory_failures.clear()
        else:
            if grade.result == "pass" and failed_mandatory:
                prog.unresolved_mandatory_failures.update(failed_mandatory)
            prog.last_explanation = reason

        prog.policy_state = _evaluate_policy_state(prog, skill=skill, config=cfg)

        # Update review only when not driven by an explicit ReviewCompleted event.
        current_review = lstate.reviews.get(attempt.skill_id)
        tz = current_review.timezone if current_review else default_tz
        assisted = (
            attempt.is_assisted
            or attempt.solution_revealed
            or attempt.highest_hint_level != HintLevel.H0
            or attempt.mode in (AssistanceMode.TUTOR, AssistanceMode.BUILD)
        )
        if attempt.assessment_kind == "delayed_review":
            already_handled = (
                attempt.attempt_id in review_completed_attempts
                or (learner_id, attempt.skill_id) in review_completed_skills
            )
            if (
                not already_handled
                and grade.result in ("pass", "fail")
                and grade.correct is not None
                and not grade.provisional
            ):
                updated_review = schedule_review(
                    current_review,
                    learner_id=learner_id,
                    skill_id=attempt.skill_id,
                    correct=bool(grade.correct),
                    assisted=assisted,
                    is_review=True,
                    now_utc=occurred_at,
                    timezone=tz,
                    review_days=cfg.learning.review_days,
                )
                if updated_review is not None:
                    lstate.reviews[attempt.skill_id] = updated_review
        elif eligible and grade.correct is True and current_review is None:
            updated_review = schedule_review(
                None,
                learner_id=learner_id,
                skill_id=attempt.skill_id,
                correct=True,
                assisted=False,
                is_review=False,
                now_utc=occurred_at,
                timezone=tz,
                review_days=cfg.learning.review_days,
            )
            if updated_review is not None:
                lstate.reviews[attempt.skill_id] = updated_review

    for event in ordered:
        etype = _event_type_name(event)
        payload = event.payload
        learner_id = event.learner_id
        lstate = _get_learner(learner_id)

        if etype == "AttemptStarted":
            ev_id = str(payload["exercise_version_id"])
            exercise = exercises.get(ev_id)
            skill_id = str(payload.get("skill_id") or (exercise.skill_id if exercise else ""))
            if not skill_id:
                raise ValidationError(f"AttemptStarted '{payload.get('attempt_id')}' is missing skill_id.")
            mode = AssistanceMode(payload.get("mode", AssistanceMode.PRACTICE))
            revealed = ev_id in lstate.revealed_exercises
            is_assisted = bool(payload.get("is_assisted", False)) or mode == AssistanceMode.TUTOR or revealed
            attempt = Attempt(
                attempt_id=str(payload["attempt_id"]),
                session_id=payload.get("session_id"),
                learner_id=learner_id,
                exercise_version_id=ev_id,
                skill_id=skill_id,
                mode=mode,
                is_assisted=is_assisted,
                solution_revealed=revealed,
                state=AttemptState.ACTIVE,
                self_attestation=SelfAttestation(payload.get("self_attestation", SelfAttestation.UNKNOWN)),
                docs_policy=str(payload.get("docs_policy", "none")),
                assessment_kind=str(payload.get("assessment_kind", "practice")),
                created_at=event.occurred_at,
                updated_at=event.occurred_at,
            )
            lstate.attempts[attempt.attempt_id] = attempt
            lstate.attempt_projects[attempt.attempt_id] = (
                str(payload["project_id"]) if payload.get("project_id") else None
            )

        elif etype == "HintRevealed":
            attempt_id = str(payload["attempt_id"])
            attempt = lstate.attempts.get(attempt_id)
            if attempt is None:
                raise ValidationError(f"HintRevealed references unknown attempt '{attempt_id}'.")
            level = HintLevel(payload.get("level") or payload.get("hint_level"))
            revealed_sol = attempt.solution_revealed or level == HintLevel.H4
            if level == HintLevel.H4:
                lstate.revealed_exercises.add(attempt.exercise_version_id)
            lstate.attempts[attempt_id] = attempt.model_copy(
                update={
                    "is_assisted": attempt.is_assisted or level != HintLevel.H0 or bool(payload.get("converted_to_assisted")),
                    "solution_revealed": revealed_sol,
                    "highest_hint_level": max(attempt.highest_hint_level, level, key=HINT_ORDER.__getitem__),
                    "hint_history": [*attempt.hint_history, {"level": level.value, "occurred_at": event.occurred_at}],
                    "updated_at": event.occurred_at,
                }
            )

        elif etype == "SolutionRevealed":
            attempt_id = str(payload["attempt_id"]) if payload.get("attempt_id") else None
            attempt = lstate.attempts.get(attempt_id) if attempt_id else None
            ev_id = str(payload.get("exercise_version_id") or (attempt.exercise_version_id if attempt else ""))
            if not ev_id:
                raise ValidationError("SolutionRevealed requires exercise_version_id or known attempt_id.")
            lstate.revealed_exercises.add(ev_id)
            if attempt is not None and attempt.state in (AttemptState.CREATED, AttemptState.ACTIVE):
                lstate.attempts[attempt.attempt_id] = attempt.model_copy(
                    update={
                        "solution_revealed": True,
                        "is_assisted": True,
                        "highest_hint_level": HintLevel.H4,
                        "updated_at": event.occurred_at,
                    }
                )

        elif etype == "AttemptConvertedToAssisted":
            attempt_id = str(payload["attempt_id"])
            attempt = lstate.attempts.get(attempt_id)
            if attempt is None:
                raise ValidationError(f"AttemptConvertedToAssisted references unknown attempt '{attempt_id}'.")
            lstate.attempts[attempt_id] = attempt.model_copy(
                update={"is_assisted": True, "updated_at": event.occurred_at}
            )

        elif etype == "AttemptSubmitted":
            attempt_id = str(payload["attempt_id"])
            attempt = lstate.attempts.get(attempt_id)
            if attempt is None:
                raise ValidationError(f"AttemptSubmitted references unknown attempt '{attempt_id}'.")
            revealed = attempt.solution_revealed or attempt.exercise_version_id in lstate.revealed_exercises
            updates: dict[str, object] = {
                "state": AttemptState.SUBMITTED,
                "submitted_at": event.occurred_at,
                "updated_at": event.occurred_at,
                "solution_revealed": revealed,
                "is_assisted": attempt.is_assisted or revealed,
            }
            if "submission_hash" in payload:
                updates["submission_hash"] = payload["submission_hash"]
            if "self_attestation" in payload and payload["self_attestation"] is not None:
                updates["self_attestation"] = SelfAttestation(payload["self_attestation"])
            if "docs_policy" in payload and payload["docs_policy"] is not None:
                updates["docs_policy"] = str(payload["docs_policy"])
            if "assessment_kind" in payload and payload["assessment_kind"] is not None:
                updates["assessment_kind"] = str(payload["assessment_kind"])
            if "is_assisted" in payload and payload["is_assisted"] is not None:
                updates["is_assisted"] = bool(updates["is_assisted"]) or bool(payload["is_assisted"])
            lstate.attempts[attempt_id] = attempt.model_copy(update=updates)

        elif etype == "AttemptAbandoned":
            attempt_id = str(payload["attempt_id"])
            attempt = lstate.attempts.get(attempt_id)
            if attempt is not None:
                lstate.attempts[attempt_id] = attempt.model_copy(
                    update={"state": AttemptState.ABANDONED, "updated_at": event.occurred_at}
                )

        elif etype == "RunCompleted":
            attempt_id = str(payload.get("attempt_id", ""))
            if attempt_id and payload.get("verification_kind"):
                lstate.run_verification_kind[attempt_id] = VerificationKind(payload["verification_kind"])

        elif etype == "GradeAccepted":
            grade = _parse_grade(payload, event.occurred_at)
            if grade.grade_id in superseded_ids:
                replacement = replacement_at_slot.get(grade.grade_id)
                if replacement is not None:
                    rep_grade = _parse_grade(replacement.payload, replacement.occurred_at)
                    _apply_effective_grade(
                        lstate,
                        learner_id,
                        rep_grade,
                        replacement.occurred_at,
                        attempt_override_ts=event.occurred_at,
                    )
                continue
            if grade.grade_id in replaced_targets:
                # Already applied cleanly at the superseded grade's original chronological slot.
                continue
            _apply_effective_grade(lstate, learner_id, grade, event.occurred_at)

        elif etype == "GradeSuperseded":
            continue

        elif etype == "ReviewScheduled":
            skill_id = str(payload["skill_id"])
            tz = str(payload.get("timezone") or default_tz)
            zone = _zone(tz)
            idx = int(payload.get("interval_index", 0))
            if payload.get("due_local_date"):
                due_local = str(payload["due_local_date"])
                due_d = date.fromisoformat(due_local)
            else:
                today = utc(event.occurred_at).astimezone(zone).date()
                days = cfg.learning.review_days[min(idx, len(cfg.learning.review_days) - 1)]
                due_d = today + timedelta(days=days)
                due_local = due_d.isoformat()
            due_utc_str = str(payload.get("due_utc") or datetime.combine(due_d, time.min, zone).astimezone(UTC).isoformat())
            lstate.reviews[skill_id] = Review(
                review_id=str(payload.get("review_id") or f"review:{learner_id}:{skill_id}"),
                learner_id=learner_id,
                skill_id=skill_id,
                due_local_date=due_local,
                due_utc=due_utc_str,
                timezone=tz,
                interval_index=idx,
                state=ReviewState(payload.get("state", ReviewState.SCHEDULED)),
                last_reviewed_at=payload.get("last_reviewed_at"),
                updated_at=event.occurred_at,
            )

        elif etype == "ReviewCompleted":
            skill_id = str(payload["skill_id"])
            current_review = lstate.reviews.get(skill_id)
            tz = str(payload.get("timezone") or (current_review.timezone if current_review else default_tz))
            updated = schedule_review(
                current_review,
                learner_id=learner_id,
                skill_id=skill_id,
                correct=bool(payload["correct"]),
                assisted=bool(payload.get("assisted", False)),
                is_review=True,
                now_utc=event.occurred_at,
                timezone=tz,
                review_days=cfg.learning.review_days,
            )
            if updated is not None:
                lstate.reviews[skill_id] = updated

        elif etype == "DataDeleted":
            _apply_data_deleted(lstate, payload)

    mastery_views: list[MasteryView] = []
    reviews: list[Review] = []
    for learner_id in sorted(learners):
        lstate = learners[learner_id]
        for skill_id in sorted(lstate.skills):
            prog = lstate.skills[skill_id]
            mastery_views.append(
                MasteryView(
                    learner_id=prog.learner_id,
                    skill_id=prog.skill_id,
                    p=prog.p,
                    p_before_last=prog.p_before_last,
                    model_version=MODEL_VERSION,
                    policy_version=policy_version,
                    policy_state=prog.policy_state,
                    evidence_ids=list(prog.evidence_ids),
                    independent_pass_count=prog.independent_pass_count,
                    distinct_passed_exercises=list(prog.distinct_passed_exercises),
                    practical_verified=prog.practical_verified,
                    first_streak_pass_at=prog.first_streak_pass_at,
                    latest_streak_pass_at=prog.latest_streak_pass_at,
                    last_explanation=prog.last_explanation,
                    updated_at=prog.updated_at,
                )
            )
        for skill_id in sorted(lstate.reviews):
            rev = lstate.reviews[skill_id]
            active_tz = cfg.learner.timezone if config is not None else rev.timezone
            today_local = now_dt.astimezone(_zone(active_tz)).date()
            if rev.state != ReviewState.COMPLETED and review_date(rev, active_tz) <= today_local:
                rev = rev.model_copy(update={"state": ReviewState.DUE})
            reviews.append(rev)

    return mastery_views, reviews
