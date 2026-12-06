"""Calendar-based reviews and deterministic budgeted recommendations."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from forge_core.config import ForgeConfig
from forge_core.domain import (
    ExerciseKind,
    ExerciseVersion,
    MasteryLabel,
    MasteryView,
    Review,
    ReviewState,
    Skill,
    SkillVersion,
)
from forge_core.errors import ValidationError


@lru_cache(maxsize=64)
def _zone(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError(f"Unknown IANA timezone: {timezone}") from exc


def utc(value: str | datetime) -> datetime:
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    if instant.utcoffset() is None:
        raise ValidationError("Timestamp must include a timezone.")
    return instant.astimezone(UTC)


def review_date(review: Review, timezone: str) -> date:
    if review.timezone == timezone:
        return date.fromisoformat(review.due_local_date)
    return utc(review.due_utc).astimezone(_zone(timezone)).date()


def schedule_review(review: Review | None, *, learner_id: str, skill_id: str, correct: bool,
                    assisted: bool, is_review: bool, now_utc: str | datetime, timezone: str,
                    review_days: list[int]) -> Review | None:
    if not review_days or any(day <= 0 for day in review_days):
        raise ValidationError("review_days must contain positive integers.")
    instant = utc(now_utc)
    zone = _zone(timezone)
    today = instant.astimezone(zone).date()
    active_review = review if review is not None and review.state != ReviewState.COMPLETED else None
    if not is_review and (active_review is not None or assisted or not correct):
        return review
    index = min(review.interval_index, len(review_days) - 1) if active_review else 0
    if is_review and not assisted:
        if not correct:
            index = 0
        elif active_review and review_date(active_review, timezone) <= today:
            index = min(index + 1, len(review_days) - 1)
        elif active_review:
            return review
    due = today + timedelta(days=1 if assisted else review_days[index])
    due_utc = datetime.combine(due, time.min, zone).astimezone(UTC)
    return Review(review_id=review.review_id if review else f"review:{learner_id}:{skill_id}",
                  learner_id=learner_id, skill_id=skill_id, due_local_date=due.isoformat(),
                  due_utc=due_utc.isoformat(), timezone=timezone, interval_index=index,
                  state=ReviewState.SCHEDULED,
                  last_reviewed_at=instant.isoformat() if is_review else None, updated_at=instant.isoformat())


class Recommendation(BaseModel):
    skill_id: str
    exercise_version_id: str
    expected_minutes: int
    due: bool
    priority: float
    top_factors: list[str]


class DailyPlan(BaseModel):
    tasks: list[Recommendation] = Field(default_factory=list)
    total_minutes: int = 0
    note: str = ""


class Scheduler:
    def __init__(self, config: ForgeConfig | None = None):
        self.config = config or ForgeConfig()

    def plan(self, skills: Mapping[str, Skill], mastery_views: Mapping[str, MasteryView],
             reviews: Mapping[str, Review], exercises: Mapping[str, ExerciseVersion], *,
             project_skills: Mapping[str, float] | None = None, misconceptions: Mapping[str, float] | None = None,
             skill_versions: Mapping[str, SkillVersion] | None = None,
             budget_minutes: int = 60, now_utc: str | datetime, timezone: str | None = None,
             allow_override_blocked: bool = False) -> DailyPlan:
        if budget_minutes < 0:
            raise ValidationError("Session budget must be nonnegative.")
        timezone = timezone or self.config.learner.timezone
        today = utc(now_utc).astimezone(_zone(timezone)).date()
        learning = self.config.learning
        demonstrated = {sid for sid, view in mastery_views.items()
                        if view.policy_state == MasteryLabel.INDEPENDENTLY_DEMONSTRATED}

        def _prereqs(skill: Skill) -> list[str]:
            direct = getattr(skill, "prerequisite_ids", None)
            if direct is not None:
                return list(direct)
            if skill_versions:
                sv = skill_versions.get(f"{skill.skill_id}@{skill.current_version}")
                if sv is not None:
                    return sv.prerequisite_ids
            return []

        blocked = {sid for sid, skill in skills.items() if not demonstrated.issuperset(_prereqs(skill))}
        candidates = []
        for exercise in exercises.values():
            sid = exercise.skill_id
            diagnostic = exercise.is_diagnostic or exercise.kind == ExerciseKind.DIAGNOSTIC
            if sid not in skills or (not allow_override_blocked and sid in blocked and not diagnostic):
                continue
            view, review = mastery_views.get(sid), reviews.get(sid)
            overdue = -1
            if review and review.state != ReviewState.COMPLETED:
                overdue = (today - review_date(review, timezone)).days
            due = overdue >= 0
            p = min(1.0, max(0.0, view.p)) if view else learning.bkt.initial
            repeated = bool(view and exercise.exercise_version_id in view.distinct_passed_exercises)
            factors = {
                "Due review": 3.0 * due,
                "Project relevance": 2.0 * min(1.0, max(0.0, (project_skills or {}).get(sid, 0))),
                "Low mastery estimate": 2.0 * (1 - p),
                "Unresolved misconception": 1.5 * min(1.0, max(0.0, (misconceptions or {}).get(sid, 0))),
                "Independent evidence gap": float(sid not in demonstrated),
                "Repeated exercise": -0.5 * repeated,
            }
            score = sum(factors.values())
            explanations = [f"{reason} ({weight:+.3g})" for reason, weight in
                            sorted(factors.items(), key=lambda pair: -abs(pair[1])) if weight]
            task = Recommendation(skill_id=sid, exercise_version_id=exercise.exercise_version_id,
                                  expected_minutes=exercise.expected_minutes, due=due, priority=score,
                                  top_factors=explanations[:3] or ["Available practice"])
            # Within a due skill prefer a fresh recall item. Skill IDs stabilize cross-skill ties.
            recall = exercise.is_recall or exercise.kind == ExerciseKind.RECALL
            passes = view.independent_pass_count if view else 0
            rank = (not due, -overdue if due else 0, passes if due else 0, p if due else 0,
                    -score, sid, due and not recall, exercise.exercise_version_id)
            candidates.append((rank, task))

        plan = DailyPlan()
        selected: set[str] = set()
        review_minutes = int(budget_minutes * learning.due_review_budget_fraction + 1e-9)
        for _, task in sorted(candidates, key=lambda pair: pair[0]):
            if task.skill_id in selected or task.expected_minutes > budget_minutes - plan.total_minutes:
                continue
            if task.due:
                if task.expected_minutes > review_minutes:
                    continue
                review_minutes -= task.expected_minutes
            selected.add(task.skill_id)
            plan.tasks.append(task)
            plan.total_minutes += task.expected_minutes
        if not plan.tasks:
            plan.note = "No eligible task fits this plan. Allow more time or select a task manually."
        return plan
