"""Conformance tests for SPEC Section 12 gates A06 through A16."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from forge_core.config import BKTConfig, ForgeConfig, LearnerConfig, LearningConfig
from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    BKTParams,
    DomainEvent,
    EventType,
    ExerciseKind,
    ExerciseVersion,
    HintLevel,
    MasteryLabel,
    MasteryView,
    Review,
    ReviewState,
    SelfAttestation,
    Skill,
    VerificationKind,
)
from forge_core.errors import StateTransitionError, ValidationError
from forge_core.learning import (
    CurriculumSkill,
    LearnerModel,
    Scheduler,
    effective_display_label,
    load_curriculum,
    replay_learning_state,
    request_hint,
    schedule_review,
)


def _skill(skill_id: str, *, prereqs: list[str] | None = None, is_practical: bool = True) -> CurriculumSkill:
    return CurriculumSkill(
        skill_id=skill_id,
        pack_id="pack.conformance",
        title=skill_id,
        description=f"Skill {skill_id}",
        track="core",
        current_version=1,
        is_practical=is_practical,
        prerequisite_ids=prereqs or [],
    )


def _exercise(
    exercise_id: str,
    skill_id: str,
    *,
    kind: ExerciseKind = ExerciseKind.IMPLEMENTATION,
    expected_minutes: int = 10,
    is_diagnostic: bool = False,
    is_transfer: bool = False,
    is_recall: bool = False,
) -> ExerciseVersion:
    return ExerciseVersion(
        exercise_version_id=f"{exercise_id}@1",
        exercise_id=exercise_id,
        skill_id=skill_id,
        skill_version=1,
        version=1,
        kind=kind,
        difficulty=2,
        expected_minutes=expected_minutes,
        runner="python",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt=f"Prompt for {exercise_id}",
        fixture_hash=f"fix-{exercise_id}",
        test_hash=f"tst-{exercise_id}",
        rubric_hash=f"rub-{exercise_id}",
        is_diagnostic=is_diagnostic or kind == ExerciseKind.DIAGNOSTIC,
        is_transfer=is_transfer or kind == ExerciseKind.TRANSFER,
        is_recall=is_recall or kind == ExerciseKind.RECALL,
    )


def test_a06_curriculum_rejects_cyclic_and_missing_prerequisites() -> None:
    """A06: Curriculum with cyclic or missing prerequisite references fails with ValidationError."""
    missing_pack = {
        "pack_id": "pack.missing",
        "version": 1,
        "title": "Missing",
        "track": "core",
        "skills": [
            {
                "skill_id": "s.child",
                "version": 1,
                "title": "Child",
                "description": "Child",
                "objectives": ["conceptual"],
                "prerequisites": ["s.nonexistent"],
            }
        ],
        "exercises": [],
    }
    with pytest.raises(ValidationError, match="Missing prerequisite"):
        load_curriculum([missing_pack])

    cyclic_pack = {
        "pack_id": "pack.cyclic",
        "version": 1,
        "title": "Cyclic",
        "track": "core",
        "skills": [
            {
                "skill_id": "s.a",
                "version": 1,
                "title": "A",
                "description": "A",
                "objectives": ["conceptual"],
                "prerequisites": ["s.b"],
            },
            {
                "skill_id": "s.b",
                "version": 1,
                "title": "B",
                "description": "B",
                "objectives": ["conceptual"],
                "prerequisites": ["s.a"],
            },
        ],
        "exercises": [],
    }
    with pytest.raises(ValidationError, match="Prerequisite cycle"):
        load_curriculum([cyclic_pack])


def test_a07_independent_attempt_blocks_hint_unless_explicitly_converted() -> None:
    """A07: Requesting a hint in INDEPENDENT mode blocks unless convert_to_assisted=True."""
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    attempt = Attempt(
        attempt_id="a07-1",
        learner_id="l1",
        exercise_version_id="ex1@1",
        skill_id="s1",
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.ACTIVE,
        created_at=t0.isoformat(),
        updated_at=t0.isoformat(),
    )

    with pytest.raises(StateTransitionError):
        request_hint(attempt, HintLevel.H1, now_utc=t0)

    updated, event_payload = request_hint(
        attempt,
        HintLevel.H1,
        convert_to_assisted=True,
        now_utc=t0 + timedelta(minutes=1),
    )
    assert updated.mode == AssistanceMode.INDEPENDENT
    assert updated.is_assisted is True
    assert updated.highest_hint_level == HintLevel.H1
    assert event_payload["converted_to_assisted"] is True


def test_a08_passed_revealed_task_recorded_assisted_no_bkt_or_gate() -> None:
    """A08: Passing an item after solution reveal records assisted and leaves BKT & gate unchanged."""
    cfg = ForgeConfig()
    skill = _skill("s1")
    ex1 = _exercise("ex1", "s1")
    ex2 = _exercise("ex2", "s1")
    exercises = {ex1.exercise_version_id: ex1, ex2.exercise_version_id: ex2}
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

    events = [
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={
                "attempt_id": "a1",
                "exercise_version_id": "ex1@1",
                "mode": AssistanceMode.PRACTICE.value,
                "self_attestation": SelfAttestation.INDEPENDENT.value,
            },
            occurred_at=t0.isoformat(),
            idempotency_key="a08-1",
        ),
        DomainEvent(
            event_type=EventType.HINT_REVEALED,
            learner_id="l1",
            payload={"attempt_id": "a1", "level": HintLevel.H4.value},
            occurred_at=(t0 + timedelta(minutes=1)).isoformat(),
            idempotency_key="a08-2",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=(t0 + timedelta(minutes=2)).isoformat(),
            idempotency_key="a08-3",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g1", "attempt_id": "a1", "result": "pass", "correct": True},
            occurred_at=(t0 + timedelta(minutes=2)).isoformat(),
            idempotency_key="a08-4",
        ),
        # Repeat of the same revealed item without hinting again still remains disqualified!
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={
                "attempt_id": "a2",
                "exercise_version_id": "ex1@1",
                "mode": AssistanceMode.INDEPENDENT.value,
                "self_attestation": SelfAttestation.INDEPENDENT.value,
            },
            occurred_at=(t0 + timedelta(hours=25)).isoformat(),
            idempotency_key="a08-5",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a2"},
            occurred_at=(t0 + timedelta(hours=25, minutes=2)).isoformat(),
            idempotency_key="a08-6",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g2", "attempt_id": "a2", "result": "pass", "correct": True},
            occurred_at=(t0 + timedelta(hours=25, minutes=2)).isoformat(),
            idempotency_key="a08-7",
        ),
    ]

    views, reviews = replay_learning_state(events, cfg, exercises, {"s1": skill}, now_utc=t0 + timedelta(hours=26))
    assert len(views) == 1
    assert views[0].p == pytest.approx(cfg.learning.bkt.initial)
    assert views[0].evidence_ids == []
    assert views[0].independent_pass_count == 0
    assert views[0].policy_state == MasteryLabel.UNASSESSED
    assert reviews == []


def test_a09_bkt_correct_independent_practice_from_default() -> None:
    """A09: Correct independent practice at p=0.25 -> posterior=0.60, updated p=0.648."""
    posterior, updated_p, _ = LearnerModel.update(0.25, True, params=BKTParams(), assessment_kind="practice")
    assert posterior == pytest.approx(0.60, abs=1e-6)
    assert updated_p == pytest.approx(0.648, abs=1e-6)


def test_a10_bkt_incorrect_independent_practice_from_default() -> None:
    """A10: Incorrect independent practice at p=0.25 -> posterior=0.04, updated p=0.1552."""
    posterior, updated_p, _ = LearnerModel.update(0.25, False, params=BKTParams(), assessment_kind="practice")
    assert posterior == pytest.approx(0.04, abs=1e-6)
    assert updated_p == pytest.approx(0.1552, abs=1e-6)


def test_a11_bkt_diagnostic_t_zero() -> None:
    """A11: Pure diagnostic at p=0.25 using correct observation -> updated p=0.60 (T=0)."""
    posterior, updated_p, _ = LearnerModel.update(0.25, True, params=BKTParams(), assessment_kind="diagnostic")
    assert posterior == pytest.approx(0.60, abs=1e-6)
    assert updated_p == pytest.approx(0.60, abs=1e-6)


def test_a12_retry_and_regrade_no_double_count_deterministic_replay() -> None:
    """A12: Duplicate events and regrade via GradeSuperseded do not double-count; replay is deterministic."""
    cfg = ForgeConfig()
    skill = _skill("s1")
    ex1 = _exercise("ex1", "s1")
    exercises = {ex1.exercise_version_id: ex1}
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

    base_events = [
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={
                "attempt_id": "a1",
                "exercise_version_id": "ex1@1",
                "mode": AssistanceMode.INDEPENDENT.value,
                "self_attestation": SelfAttestation.INDEPENDENT.value,
            },
            occurred_at=t0.isoformat(),
            idempotency_key="a12-start",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=(t0 + timedelta(minutes=1)).isoformat(),
            idempotency_key="a12-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g1", "attempt_id": "a1", "result": "fail", "correct": False},
            occurred_at=(t0 + timedelta(minutes=2)).isoformat(),
            idempotency_key="a12-g1",
        ),
        DomainEvent(
            event_type=EventType.GRADE_SUPERSEDED,
            learner_id="l1",
            payload={"grade_id": "g1", "superseded_by_grade_id": "g2"},
            occurred_at=(t0 + timedelta(minutes=3)).isoformat(),
            idempotency_key="a12-sup",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={
                "grade_id": "g2",
                "attempt_id": "a1",
                "supersedes_grade_id": "g1",
                "result": "pass",
                "correct": True,
            },
            occurred_at=(t0 + timedelta(minutes=4)).isoformat(),
            idempotency_key="a12-g2",
        ),
    ]
    # Duplicate submission/grade retry with same idempotency_key
    retried = [*base_events, base_events[1], base_events[4]]
    views, _ = replay_learning_state(retried, cfg, exercises, {"s1": skill}, now_utc=t0 + timedelta(hours=1))
    assert len(views) == 1
    assert views[0].p == pytest.approx(0.648, abs=1e-6)
    assert views[0].evidence_ids == ["g2"]
    assert views[0].independent_pass_count == 1
    assert views[0].distinct_passed_exercises == ["ex1@1"]


def test_a13_high_p_without_delayed_independent_evidence_not_demonstrated() -> None:
    """A13: High p >= 0.85 without 24h delayed independent evidence stays PRACTICING, not demonstrated."""
    cfg = ForgeConfig(learning=LearningConfig(bkt=BKTConfig(initial=0.70), delayed_hours=24))
    skill = _skill("s1")
    ex1 = _exercise("ex1", "s1", kind=ExerciseKind.IMPLEMENTATION)
    ex2 = _exercise("ex2", "s1", kind=ExerciseKind.TRANSFER)
    exercises = {ex1.exercise_version_id: ex1, ex2.exercise_version_id: ex2}
    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=4)  # Only 4 hours later (< 24h)

    events = [
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a1", "exercise_version_id": "ex1@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t0.isoformat(),
            idempotency_key="a13-1",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=t0.isoformat(),
            idempotency_key="a13-2",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g1", "attempt_id": "a1", "result": "pass", "correct": True},
            occurred_at=t0.isoformat(),
            idempotency_key="a13-3",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a2", "exercise_version_id": "ex2@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t1.isoformat(),
            idempotency_key="a13-4",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a2"},
            occurred_at=t1.isoformat(),
            idempotency_key="a13-5",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g2", "attempt_id": "a2", "result": "pass", "correct": True},
            occurred_at=t1.isoformat(),
            idempotency_key="a13-6",
        ),
    ]

    views, _ = replay_learning_state(events, cfg, exercises, {"s1": skill}, now_utc=t1 + timedelta(hours=1))
    assert views[0].p >= 0.85
    assert views[0].independent_pass_count == 2
    assert views[0].policy_state != MasteryLabel.INDEPENDENTLY_DEMONSTRATED
    assert views[0].policy_state == MasteryLabel.PRACTICING


def test_a14_two_distinct_passes_delayed_practical_and_subsequent_failure_reset() -> None:
    """A14: Two distinct passes + >=24h delayed practical pass + p>=0.85 demonstrates; subsequent fail resets."""
    cfg = ForgeConfig(learning=LearningConfig(bkt=BKTConfig(initial=0.50), delayed_hours=24))
    skill = _skill("s1", is_practical=True)
    ex1 = _exercise("ex1", "s1", kind=ExerciseKind.IMPLEMENTATION)
    ex2 = _exercise("ex2", "s1", kind=ExerciseKind.TRANSFER)
    ex3 = _exercise("ex3", "s1", kind=ExerciseKind.DEBUGGING)
    exercises = {e.exercise_version_id: e for e in (ex1, ex2, ex3)}

    t0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=25)
    t2 = t1 + timedelta(hours=1)

    events = [
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a1", "exercise_version_id": "ex1@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t0.isoformat(),
            idempotency_key="a14-1",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=t0.isoformat(),
            idempotency_key="a14-2",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g1", "attempt_id": "a1", "result": "pass", "correct": True},
            occurred_at=t0.isoformat(),
            idempotency_key="a14-3",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a2", "exercise_version_id": "ex2@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t1.isoformat(),
            idempotency_key="a14-4",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a2"},
            occurred_at=t1.isoformat(),
            idempotency_key="a14-5",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g2", "attempt_id": "a2", "result": "pass", "correct": True},
            occurred_at=t1.isoformat(),
            idempotency_key="a14-6",
        ),
    ]

    views, _ = replay_learning_state(events, cfg, exercises, {"s1": skill}, now_utc=t1 + timedelta(minutes=5))
    assert views[0].p >= 0.85
    assert views[0].practical_verified is True
    assert views[0].distinct_passed_exercises == ["ex1@1", "ex2@1"]
    assert views[0].evidence_ids == ["g1", "g2"]
    assert views[0].policy_state == MasteryLabel.INDEPENDENTLY_DEMONSTRATED

    # Subsequent independent failure resets the demonstration streak.
    after_fail_events = [
        *events,
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a3", "exercise_version_id": "ex3@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t2.isoformat(),
            idempotency_key="a14-7",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a3"},
            occurred_at=t2.isoformat(),
            idempotency_key="a14-8",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g3", "attempt_id": "a3", "result": "fail", "correct": False},
            occurred_at=t2.isoformat(),
            idempotency_key="a14-9",
        ),
    ]
    views_after, _ = replay_learning_state(after_fail_events, cfg, exercises, {"s1": skill}, now_utc=t2 + timedelta(minutes=5))
    assert views_after[0].independent_pass_count == 0
    assert views_after[0].distinct_passed_exercises == []
    assert views_after[0].practical_verified is False
    assert views_after[0].policy_state != MasteryLabel.INDEPENDENTLY_DEMONSTRATED


def test_a15_spaced_review_advancement_reset_assisted_overdue_dst_and_timezone_change() -> None:
    """A15: [1,3,7,14,30] progression, reset, assisted 1-day retry, overdue, DST & timezone shifts."""
    days = [1, 3, 7, 14, 30]
    chi = ZoneInfo("America/Chicago")

    # 1. DST spring-forward boundary in America/Chicago (2026-03-08):
    # At 2026-03-07 23:30 CST (already 2026-03-08 05:30 UTC), local date is 2026-03-07.
    t_pre_spring = datetime(2026, 3, 7, 23, 30, tzinfo=chi)
    rev = schedule_review(
        None,
        learner_id="l1",
        skill_id="s1",
        correct=True,
        assisted=False,
        is_review=False,
        now_utc=t_pre_spring,
        timezone="America/Chicago",
        review_days=days,
    )
    assert rev is not None
    assert rev.due_local_date == "2026-03-08"
    assert rev.interval_index == 0

    # Morning of spring-forward day (only ~8.5 hours later, CDT -05:00): due on local calendar date 2026-03-08!
    t_spring_morning = datetime(2026, 3, 8, 8, 0, tzinfo=chi)
    rev = schedule_review(
        rev,
        learner_id="l1",
        skill_id="s1",
        correct=True,
        assisted=False,
        is_review=True,
        now_utc=t_spring_morning,
        timezone="America/Chicago",
        review_days=days,
    )
    assert rev is not None
    assert rev.interval_index == 1
    assert rev.due_local_date == "2026-03-11"  # +3 days

    # Assisted due review schedules 1-day independent retry without advancing interval_index.
    t_due_3 = datetime(2026, 3, 11, 10, 0, tzinfo=chi)
    rev = schedule_review(
        rev,
        learner_id="l1",
        skill_id="s1",
        correct=True,
        assisted=True,
        is_review=True,
        now_utc=t_due_3,
        timezone="America/Chicago",
        review_days=days,
    )
    assert rev is not None
    assert rev.interval_index == 1  # NOT advanced
    assert rev.due_local_date == "2026-03-12"  # 1-day retry

    # Independent success on retry advances to index 2 (7 days), then index 3 (14 days), then index 4 (30 days).
    rev = schedule_review(
        rev, learner_id="l1", skill_id="s1", correct=True, assisted=False, is_review=True,
        now_utc=datetime(2026, 3, 12, 10, 0, tzinfo=chi), timezone="America/Chicago", review_days=days,
    )
    assert rev is not None and rev.interval_index == 2 and rev.due_local_date == "2026-03-19"
    rev = schedule_review(
        rev, learner_id="l1", skill_id="s1", correct=True, assisted=False, is_review=True,
        now_utc=datetime(2026, 3, 19, 10, 0, tzinfo=chi), timezone="America/Chicago", review_days=days,
    )
    assert rev is not None and rev.interval_index == 3 and rev.due_local_date == "2026-04-02"
    rev = schedule_review(
        rev, learner_id="l1", skill_id="s1", correct=True, assisted=False, is_review=True,
        now_utc=datetime(2026, 4, 2, 10, 0, tzinfo=chi), timezone="America/Chicago", review_days=days,
    )
    assert rev is not None and rev.interval_index == 4 and rev.due_local_date == "2026-05-02"

    # Incorrect independent review resets to index 0 (1 day).
    rev = schedule_review(
        rev, learner_id="l1", skill_id="s1", correct=False, assisted=False, is_review=True,
        now_utc=datetime(2026, 5, 2, 10, 0, tzinfo=chi), timezone="America/Chicago", review_days=days,
    )
    assert rev is not None and rev.interval_index == 0 and rev.due_local_date == "2026-05-03"

    # 2. DST fall-back boundary in America/Chicago (2026-11-01, 25-hour day):
    t_fall = datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=chi)
    rev_fall = schedule_review(
        None,
        learner_id="l1",
        skill_id="s2",
        correct=True,
        assisted=False,
        is_review=False,
        now_utc=t_fall,
        timezone="America/Chicago",
        review_days=days,
    )
    assert rev_fall is not None
    assert rev_fall.due_local_date == "2026-11-02"

    # 3. Timezone change (Tokyo UTC+9 -> Chicago UTC-6): due_utc converts accurately.
    tokyo = ZoneInfo("Asia/Tokyo")
    rev_tokyo = schedule_review(
        None,
        learner_id="l1",
        skill_id="s3",
        correct=True,
        assisted=False,
        is_review=False,
        now_utc=datetime(2026, 6, 1, 10, 0, tzinfo=tokyo),
        timezone="Asia/Tokyo",
        review_days=days,
    )
    assert rev_tokyo is not None
    assert rev_tokyo.due_local_date == "2026-06-02"  # 2026-06-01T15:00:00+00:00

    # Overdue preservation via replay: no duplicates, no BKT decay, label becomes REVIEW_DUE regardless of high p.
    cfg = ForgeConfig(learner=LearnerConfig(timezone="America/Chicago"))
    skill = _skill("s3")
    ex1 = _exercise("ex1", "s3")
    events = [
        DomainEvent(
            event_type=EventType.REVIEW_SCHEDULED,
            learner_id="l1",
            payload={
                "skill_id": "s3",
                "due_local_date": rev_tokyo.due_local_date,
                "due_utc": rev_tokyo.due_utc,
                "timezone": "Asia/Tokyo",
                "interval_index": 0,
            },
            occurred_at="2026-06-01T01:00:00+00:00",
            idempotency_key="a15-sched",
        ),
    ]
    # Learner switched to America/Chicago; at 2026-06-05 it is overdue with 1 review record.
    _, replayed_reviews = replay_learning_state(
        events, cfg, {ex1.exercise_version_id: ex1}, {"s3": skill}, now_utc="2026-06-05T18:00:00+00:00"
    )
    assert len(replayed_reviews) == 1
    assert replayed_reviews[0].state == ReviewState.DUE

    high_view = MasteryView(
        learner_id="l1",
        skill_id="s3",
        p=0.95,
        model_version="bkt-v1",
        policy_version=cfg.policy_version(),
        policy_state=MasteryLabel.INDEPENDENTLY_DEMONSTRATED,
        updated_at="2026-06-01T01:00:00+00:00",
    )
    assert effective_display_label(
        high_view, replayed_reviews[0], date(2026, 6, 5), timezone="America/Chicago"
    ) == MasteryLabel.REVIEW_DUE
    assert high_view.p == 0.95  # Never decayed by scheduler


def test_a16_daily_plan_within_budget_override_and_1000_skill_latency() -> None:
    """A16: 30-min session reserves <=40% (12m) for due reviews, ranks remaining, supports overrides, <1s for 1,000 skills."""
    cfg = ForgeConfig()
    scheduler = Scheduler(cfg)
    now = datetime(2026, 4, 10, 14, 0, tzinfo=UTC)

    skills = {
        "s.due1": _skill("s.due1"),
        "s.due2": _skill("s.due2"),
        "s.new": _skill("s.new"),
        "s.blocked": _skill("s.blocked", prereqs=["s.new"]),
    }
    exercises = {
        "ex.due1@1": _exercise("ex.due1", "s.due1", kind=ExerciseKind.RECALL, expected_minutes=8),
        "ex.due2@1": _exercise("ex.due2", "s.due2", kind=ExerciseKind.RECALL, expected_minutes=8),
        "ex.new@1": _exercise("ex.new", "s.new", kind=ExerciseKind.IMPLEMENTATION, expected_minutes=15),
        "ex.blocked@1": _exercise("ex.blocked", "s.blocked", kind=ExerciseKind.IMPLEMENTATION, expected_minutes=7),
    }
    reviews = {
        "s.due1": Review(
            review_id="r1",
            learner_id="l1",
            skill_id="s.due1",
            due_local_date="2026-04-05",  # 5 days overdue (picked over s.due2)
            due_utc="2026-04-05T05:00:00+00:00",
            timezone="America/Chicago",
            interval_index=1,
            state=ReviewState.DUE,
            updated_at="2026-04-01T00:00:00+00:00",
        ),
        "s.due2": Review(
            review_id="r2",
            learner_id="l1",
            skill_id="s.due2",
            due_local_date="2026-04-09",  # 1 day overdue
            due_utc="2026-04-09T05:00:00+00:00",
            timezone="America/Chicago",
            interval_index=1,
            state=ReviewState.DUE,
            updated_at="2026-04-08T00:00:00+00:00",
        ),
    }

    plan = scheduler.plan(
        skills,
        {},
        reviews,
        exercises,
        project_skills={"s.new": 1.0},
        budget_minutes=30,
        now_utc=now,
    )
    assert [t.skill_id for t in plan.tasks] == ["s.due1", "s.new"]
    assert plan.total_minutes == 23
    assert all(len(t.top_factors) >= 1 for t in plan.tasks)
    assert "Due review" in plan.tasks[0].top_factors[0]

    # Overriding blocked prerequisites allows scheduling s.blocked within the remaining 7 minutes.
    override_plan = scheduler.plan(
        skills,
        {},
        reviews,
        exercises,
        project_skills={"s.new": 1.0},
        budget_minutes=30,
        now_utc=now,
        allow_override_blocked=True,
    )
    assert [t.skill_id for t in override_plan.tasks] == ["s.due1", "s.new", "s.blocked"]
    assert override_plan.total_minutes == 30

    # No due reviews & empty content edge case:
    no_due_plan = scheduler.plan(
        {"s.new": skills["s.new"]},
        {},
        {},
        {"ex.new@1": exercises["ex.new@1"]},
        budget_minutes=30,
        now_utc=now,
    )
    assert [t.skill_id for t in no_due_plan.tasks] == ["s.new"]
    empty_plan = scheduler.plan({}, {}, {}, {}, budget_minutes=30, now_utc=now)
    assert empty_plan.tasks == []
    assert empty_plan.note

    # Performance requirement: 1,000 unblocked skills (due + new) planned under 1.0 second.
    big_skills: dict[str, Skill] = {}
    big_exercises: dict[str, ExerciseVersion] = {}
    big_views: dict[str, MasteryView] = {}
    big_reviews: dict[str, Review] = {}
    for i in range(1000):
        sid = f"skill.{i:04d}"
        big_skills[sid] = _skill(sid)
        big_exercises[f"ex.{i:04d}@1"] = _exercise(f"ex.{i:04d}", sid, expected_minutes=10)
        if i % 5 == 0:
            big_reviews[sid] = Review(
                review_id=f"rev.{i}",
                learner_id="l1",
                skill_id=sid,
                due_local_date="2026-04-08",
                due_utc="2026-04-08T05:00:00+00:00",
                timezone="America/Chicago",
                interval_index=0,
                state=ReviewState.DUE,
                updated_at="2026-04-07T00:00:00+00:00",
            )

    t_start = time.perf_counter()
    big_plan = scheduler.plan(big_skills, big_views, big_reviews, big_exercises, budget_minutes=60, now_utc=now)
    elapsed_s = time.perf_counter() - t_start
    assert elapsed_s < 1.0
    assert big_plan.total_minutes == 60
    assert len(big_plan.tasks) == 6
    assert sum(t.expected_minutes for t in big_plan.tasks if t.due) == 20  # <= 40% of 60 = 24m
