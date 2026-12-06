"""Unit and Hypothesis property tests for the deterministic FORGE learning engine."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from forge_core.config import BKTConfig, ForgeConfig, LearningConfig
from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    BKTParams,
    DomainEvent,
    EventType,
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
from forge_core.errors import StateTransitionError, ValidationError
from forge_core.learning import (
    DEFAULT_LIMITATIONS,
    EPSILON,
    CurriculumSkill,
    LearnerModel,
    Scheduler,
    check_content_migration,
    convert_attempt_to_assisted,
    effective_display_label,
    evaluate_learning_effectiveness,
    is_bkt_eligible,
    load_curriculum,
    replay_learning_state,
    request_hint,
    reveal_solution,
)


def _skill(skill_id: str, *, prereqs: list[str] | None = None, is_practical: bool = True, version: int = 1) -> CurriculumSkill:
    return CurriculumSkill(
        skill_id=skill_id,
        pack_id="pack.test",
        title=skill_id,
        description=f"Skill {skill_id}",
        track="core",
        current_version=version,
        is_practical=is_practical,
        prerequisite_ids=prereqs or [],
    )


def _exercise(
    exercise_id: str,
    skill_id: str,
    *,
    kind: ExerciseKind = ExerciseKind.IMPLEMENTATION,
    expected_minutes: int = 15,
    difficulty: int = 2,
    verification_kind: VerificationKind = VerificationKind.VERIFIED_EXECUTION,
    version: int = 1,
    skill_version: int = 1,
    is_diagnostic: bool = False,
    is_transfer: bool = False,
    is_recall: bool = False,
) -> ExerciseVersion:
    return ExerciseVersion(
        exercise_version_id=f"{exercise_id}@{version}",
        exercise_id=exercise_id,
        skill_id=skill_id,
        skill_version=skill_version,
        version=version,
        kind=kind,
        difficulty=difficulty,
        expected_minutes=expected_minutes,
        runner="python" if verification_kind == VerificationKind.VERIFIED_EXECUTION else "manual",
        verification_kind=verification_kind,
        prompt=f"Prompt for {exercise_id}",
        fixture_hash=f"fix-{exercise_id}",
        test_hash=f"tst-{exercise_id}",
        rubric_hash=f"rub-{exercise_id}",
        is_diagnostic=is_diagnostic or kind == ExerciseKind.DIAGNOSTIC,
        is_transfer=is_transfer or kind == ExerciseKind.TRANSFER,
        is_recall=is_recall or kind == ExerciseKind.RECALL,
    )


def _pack_dict(
    pack_id: str,
    skills: list[dict[str, Any]],
    exercises: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "pack_id": pack_id,
        "version": 1,
        "title": f"Pack {pack_id}",
        "track": "core",
        "skills": skills,
        "exercises": exercises,
    }


def _valid_bkt_params() -> st.SearchStrategy[BKTParams]:
    return st.builds(
        BKTParams,
        p0=st.floats(min_value=1e-4, max_value=1 - 1e-4, allow_nan=False, allow_infinity=False),
        T=st.floats(min_value=0.0, max_value=0.95, allow_nan=False, allow_infinity=False),
        G=st.floats(min_value=1e-4, max_value=0.45, allow_nan=False, allow_infinity=False),
        S=st.floats(min_value=1e-4, max_value=0.45, allow_nan=False, allow_infinity=False),
    )


@st.composite
def _dag_edges(draw: st.DrawStrategy) -> tuple[list[str], dict[str, list[str]]]:
    n = draw(st.integers(min_value=1, max_value=10))
    order = draw(st.permutations([f"s{i}" for i in range(n)]))
    prereqs: dict[str, list[str]] = {sid: [] for sid in order}
    for i in range(n):
        for j in range(i):
            if draw(st.booleans()):
                prereqs[order[i]].append(order[j])
    return list(order), prereqs


# ---------------------------------------------------------------------------
# Hypothesis Property Tests
# ---------------------------------------------------------------------------


@given(
    params=_valid_bkt_params(),
    p_init=st.floats(min_value=-0.5, max_value=1.5, allow_nan=False, allow_infinity=False),
    observations=st.lists(
        st.tuples(st.booleans(), st.sampled_from(["practice", "diagnostic", "delayed_review"])),
        min_size=1,
        max_size=25,
    ),
)
@settings(max_examples=80)
def test_property_bkt_stays_within_epsilon_bounds(
    params: BKTParams,
    p_init: float,
    observations: list[tuple[bool, str]],
) -> None:
    p = p_init
    for correct, kind in observations:
        posterior, p, explanation = LearnerModel.update(p, correct, params=params, assessment_kind=kind)
        assert 0.0 < posterior < 1.0
        assert EPSILON <= p <= 1.0 - EPSILON
        assert explanation


@given(
    params=_valid_bkt_params(),
    p=st.floats(min_value=1e-4, max_value=1 - 1e-4, allow_nan=False, allow_infinity=False),
    assessment_kind=st.sampled_from(["practice", "diagnostic", "delayed_review"]),
)
@settings(max_examples=80)
def test_property_bkt_correct_strictly_exceeds_incorrect(
    params: BKTParams,
    p: float,
    assessment_kind: str,
) -> None:
    post_ok, new_ok, _ = LearnerModel.update(p, True, params=params, assessment_kind=assessment_kind)
    post_bad, new_bad, _ = LearnerModel.update(p, False, params=params, assessment_kind=assessment_kind)
    assert post_ok > p > post_bad
    assert new_ok > new_bad


@given(dag=_dag_edges())
@settings(max_examples=60)
def test_property_curriculum_dag_acyclicity_and_cycle_rejection(
    dag: tuple[list[str], dict[str, list[str]]],
) -> None:
    nodes, prereqs = dag
    skills = [
        {
            "skill_id": sid,
            "version": 1,
            "title": sid,
            "description": sid,
            "objectives": ["conceptual"],
            "prerequisites": prereqs[sid],
        }
        for sid in nodes
    ]
    graph = load_curriculum([_pack_dict("pack.dag", skills, [])])
    pos = {sid: idx for idx, sid in enumerate(graph.topological_order)}
    assert set(pos) == set(nodes)
    for sid in nodes:
        for parent in prereqs[sid]:
            assert pos[parent] < pos[sid]

    # Introducing a back-edge from the earliest node to the latest node creates a cycle.
    if len(nodes) >= 2:
        cyclic = [dict(s) for s in skills]
        # Build chain edge so nodes[0] depends on nodes[-1] while nodes[-1] transitively depends on nodes[0].
        for idx in range(1, len(nodes)):
            cyclic[idx]["prerequisites"] = sorted({*cyclic[idx]["prerequisites"], nodes[idx - 1]})
        cyclic[0]["prerequisites"] = sorted({*cyclic[0]["prerequisites"], nodes[-1]})
        with pytest.raises(ValidationError, match="cycle"):
            load_curriculum([_pack_dict("pack.cycle", cyclic, [])])


@given(
    outcomes=st.lists(
        st.tuples(
            st.booleans(),
            st.booleans(),
            st.integers(min_value=1, max_value=72),
        ),
        min_size=1,
        max_size=12,
    ),
)
@settings(max_examples=50)
def test_property_replay_determinism_and_idempotence(
    outcomes: list[tuple[bool, bool, int]],
) -> None:
    cfg = ForgeConfig()
    skill = _skill("s1")
    exercises: dict[str, ExerciseVersion] = {}
    events: list[LearningEvent] = []
    t = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    seq = 1

    for idx, (passed, assisted, gap_hours) in enumerate(outcomes):
        t = t + timedelta(hours=gap_hours)
        ev_id = f"ex{idx}@1"
        exercises[ev_id] = _exercise(f"ex{idx}", "s1")
        att_id = f"a{idx}"
        events.append(
            LearningEvent(
                event_id=f"e-{seq}",
                learner_id="l1",
                event_type=EventType.ATTEMPT_STARTED,
                payload={
                    "attempt_id": att_id,
                    "exercise_version_id": ev_id,
                    "skill_id": "s1",
                    "mode": AssistanceMode.PRACTICE.value,
                    "self_attestation": SelfAttestation.INDEPENDENT.value,
                },
                occurred_at=t.isoformat(),
                sequence=seq,
                idempotency_key=f"k-{seq}",
            )
        )
        seq += 1
        if assisted:
            events.append(
                LearningEvent(
                    event_id=f"e-{seq}",
                    learner_id="l1",
                    event_type=EventType.HINT_REVEALED,
                    payload={"attempt_id": att_id, "level": HintLevel.H1.value},
                    occurred_at=(t + timedelta(minutes=1)).isoformat(),
                    sequence=seq,
                    idempotency_key=f"k-{seq}",
                )
            )
            seq += 1
        events.append(
            LearningEvent(
                event_id=f"e-{seq}",
                learner_id="l1",
                event_type=EventType.ATTEMPT_SUBMITTED,
                payload={"attempt_id": att_id},
                occurred_at=(t + timedelta(minutes=2)).isoformat(),
                sequence=seq,
                idempotency_key=f"k-{seq}",
            )
        )
        seq += 1
        events.append(
            LearningEvent(
                event_id=f"e-{seq}",
                learner_id="l1",
                event_type=EventType.GRADE_ACCEPTED,
                payload={
                    "grade_id": f"g-{idx}",
                    "attempt_id": att_id,
                    "result": "pass" if passed else "fail",
                    "correct": passed,
                },
                occurred_at=(t + timedelta(minutes=3)).isoformat(),
                sequence=seq,
                idempotency_key=f"k-{seq}",
            )
        )
        seq += 1

    now = (t + timedelta(days=1)).isoformat()
    views1, reviews1 = replay_learning_state(events, cfg, exercises, {"s1": skill}, now_utc=now)
    duplicated = events + [events[0], events[-1]]
    views2, reviews2 = replay_learning_state(list(reversed(duplicated)), cfg, exercises, {"s1": skill}, now_utc=now)
    assert views1 == views2
    assert reviews1 == reviews2


@given(
    budget_minutes=st.integers(min_value=0, max_value=180),
    review_fraction=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    due_flags=st.lists(st.booleans(), min_size=1, max_size=12),
    durations=st.lists(st.integers(min_value=5, max_value=45), min_size=1, max_size=12),
)
@settings(max_examples=60)
def test_property_scheduler_respects_total_and_review_budgets(
    budget_minutes: int,
    review_fraction: float,
    due_flags: list[bool],
    durations: list[int],
) -> None:
    count = min(len(due_flags), len(durations))
    cfg = ForgeConfig(learning=LearningConfig(due_review_budget_fraction=review_fraction))
    scheduler = Scheduler(cfg)
    now = datetime(2026, 2, 10, 14, 0, tzinfo=UTC)
    skills: dict[str, Skill] = {}
    exercises: dict[str, ExerciseVersion] = {}
    reviews: dict[str, Review] = {}
    for i in range(count):
        sid = f"s{i}"
        skills[sid] = _skill(sid)
        exercises[f"ex{i}@1"] = _exercise(f"ex{i}", sid, expected_minutes=durations[i])
        if due_flags[i]:
            reviews[sid] = Review(
                review_id=f"r:{sid}",
                learner_id="l1",
                skill_id=sid,
                due_local_date="2026-02-09",
                due_utc="2026-02-09T06:00:00+00:00",
                timezone="America/Chicago",
                interval_index=0,
                state=ReviewState.DUE,
                updated_at="2026-02-08T00:00:00+00:00",
            )
    plan = scheduler.plan(skills, {}, reviews, exercises, budget_minutes=budget_minutes, now_utc=now)
    assert plan.total_minutes == sum(t.expected_minutes for t in plan.tasks)
    assert plan.total_minutes <= budget_minutes
    due_minutes = sum(t.expected_minutes for t in plan.tasks if t.due)
    assert due_minutes <= int(budget_minutes * review_fraction + 1e-9)
    assert len({t.skill_id for t in plan.tasks}) == len(plan.tasks)


# ---------------------------------------------------------------------------
# Unit Tests for Graph, BKT, Assistance, Mastery, Evaluation
# ---------------------------------------------------------------------------


def test_curriculum_pack_directory_parsing_all_fields_and_migration(tmp_path: Path) -> None:
    pack_dir = tmp_path / "backend"
    pack_dir.mkdir()
    pack_v1 = {
        "pack_id": "pack.backend",
        "version": 1,
        "title": "Backend",
        "track": "backend",
        "skills": [
            {
                "skill_id": "backend.sql",
                "version": 1,
                "title": "SQL",
                "description": "Queries",
                "objectives": ["conceptual", "implementation"],
                "prerequisites": [],
            },
            {
                "skill_id": "backend.rls",
                "version": 1,
                "title": "RLS",
                "description": "Row level security",
                "objectives": ["implementation", "debugging", "transfer"],
                "prerequisites": ["backend.sql"],
            },
        ],
        "exercises": [
            {
                "exercise_id": "rls-owner",
                "version": 1,
                "skill_id": "backend.rls",
                "skill_version": 1,
                "kind": "implementation",
                "difficulty": 3,
                "expected_minutes": 20,
                "runner": "postgres-local",
                "verification_kind": "simulated_environment",
                "simulation_label": "Local Postgres RLS emulator",
                "entry_command_template": "psql -f {file}",
                "file_allowlist": ["policy.sql"],
                "public_tests": ["tests/public.sql"],
                "protected_tests": ["tests/protected.sql"],
                "solution_ref": "solutions/owner.sql",
                "negative_solution_ref": "solutions/bad_owner.sql",
                "prompt": "Write an owner-only RLS policy",
                "prompt_vi": "Viet chinh sach RLS chi cho phep chu so huu",
            }
        ],
    }
    (pack_dir / "pack.yaml").write_text(yaml.safe_dump(pack_v1), encoding="utf-8")

    graph_v1 = load_curriculum(tmp_path)
    assert graph_v1.topological_order == ["backend.sql", "backend.rls"]
    ex = graph_v1.exercises["rls-owner@1"]
    assert ex.runner == "postgres-local"
    assert ex.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
    assert ex.simulation_label == "Local Postgres RLS emulator"
    assert ex.entry_command_template == "psql -f {file}"
    assert ex.file_allowlist == ["policy.sql"]
    assert ex.public_tests == ["tests/public.sql"]
    assert ex.protected_tests == ["tests/protected.sql"]
    assert ex.solution_ref == "solutions/owner.sql"
    assert ex.negative_solution_ref == "solutions/bad_owner.sql"
    assert ex.prompt_vi == "Viet chinh sach RLS chi cho phep chu so huu"

    # Version bump triggers content migration detection.
    pack_v2 = yaml.safe_load((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
    pack_v2["exercises"][0]["version"] = 2
    graph_v2 = load_curriculum([pack_v2])
    assert check_content_migration(graph_v1.versions, graph_v2) == {"backend.rls"}


@pytest.mark.parametrize(
    "bad_path",
    ["../escape.py", "/etc/passwd", "C:rel.py", "C:\\win.py", "dir\\sub.py", ""],
)
def test_curriculum_rejects_unsafe_paths_and_missing_simulation_label(bad_path: str) -> None:
    pack = _pack_dict(
        "pack.bad",
        [{"skill_id": "s1", "version": 1, "title": "S1", "description": "D", "objectives": ["implementation"]}],
        [
            {
                "exercise_id": "ex1",
                "version": 1,
                "skill_id": "s1",
                "skill_version": 1,
                "kind": "implementation",
                "difficulty": 1,
                "expected_minutes": 10,
                "prompt": "Solve",
                "solution_ref": bad_path,
            }
        ],
    )
    with pytest.raises(ValidationError, match="unsafe pack path"):
        load_curriculum([pack])

    sim_missing_label = _pack_dict(
        "pack.sim",
        [{"skill_id": "s1", "version": 1, "title": "S1", "description": "D", "objectives": ["implementation"]}],
        [
            {
                "exercise_id": "ex1",
                "version": 1,
                "skill_id": "s1",
                "skill_version": 1,
                "kind": "implementation",
                "difficulty": 1,
                "expected_minutes": 10,
                "prompt": "Solve",
                "verification_kind": "simulated_environment",
            }
        ],
    )
    with pytest.raises(ValidationError, match="simulation_label"):
        load_curriculum([sim_missing_label])


def test_bkt_validation_and_eligibility_filters() -> None:
    with pytest.raises(ValidationError):
        LearnerModel.update(0.5, True, params=BKTParams(p0=0.25, T=0.12, G=0.6, S=0.4))
    with pytest.raises(ValidationError):
        LearnerModel.update(float("nan"), True, params=BKTParams())

    # T=0 is valid per BKTConfig.
    post, updated, _ = LearnerModel.update(0.25, True, params=BKTParams(p0=0.25, T=0.0, G=0.2, S=0.1))
    assert post == pytest.approx(0.60, abs=1e-6)
    assert updated == pytest.approx(0.60, abs=1e-6)

    base_attempt = Attempt(
        attempt_id="a1",
        learner_id="l1",
        exercise_version_id="ex1@1",
        skill_id="s1",
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.SUBMITTED,
        self_attestation=SelfAttestation.INDEPENDENT,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:10:00+00:00",
    )
    base_grade = Grade(
        grade_id="g1",
        attempt_id="a1",
        rubric_version="1",
        result="pass",
        correct=True,
        created_at="2026-01-01T00:10:00+00:00",
    )
    assert is_bkt_eligible(base_attempt, base_grade, prior_graded_exercises=set(), revealed_exercises=set())[0]

    # Disqualified cases: BUILD, TUTOR, ABANDONED, EVALUATION_FAILED, UNKNOWN attestation, infra_error, mandatory fail
    assert not is_bkt_eligible(
        base_attempt.model_copy(update={"mode": AssistanceMode.BUILD}),
        base_grade,
        prior_graded_exercises=set(),
        revealed_exercises=set(),
    )[0]
    assert not is_bkt_eligible(
        base_attempt.model_copy(update={"state": AttemptState.EVALUATION_FAILED}),
        base_grade,
        prior_graded_exercises=set(),
        revealed_exercises=set(),
    )[0]
    assert not is_bkt_eligible(
        base_attempt.model_copy(update={"self_attestation": SelfAttestation.UNKNOWN}),
        base_grade,
        prior_graded_exercises=set(),
        revealed_exercises=set(),
    )[0]
    assert not is_bkt_eligible(
        base_attempt,
        base_grade.model_copy(update={"result": "infra_error", "correct": None}),
        prior_graded_exercises=set(),
        revealed_exercises=set(),
    )[0]
    assert not is_bkt_eligible(
        base_attempt,
        base_grade.model_copy(
            update={"evidence": [RubricItemResult(criterion_id="c1", passed=False, mandatory=True)]}
        ),
        prior_graded_exercises=set(),
        revealed_exercises=set(),
    )[0]


def test_assistance_editability_conversion_and_monotonic_history() -> None:
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    active = Attempt(
        attempt_id="a1",
        learner_id="l1",
        exercise_version_id="ex1@1",
        skill_id="s1",
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.ACTIVE,
        created_at=t0.isoformat(),
        updated_at=t0.isoformat(),
    )

    converted, conv_payload = convert_attempt_to_assisted(active, reason="learner stuck", now_utc=t0)
    assert converted.mode == AssistanceMode.INDEPENDENT
    assert converted.is_assisted is True
    assert conv_payload["is_assisted"] is True

    h2, _ = request_hint(converted, HintLevel.H2, now_utc=t0 + timedelta(minutes=1))
    h1, _ = request_hint(h2, HintLevel.H1, now_utc=t0 + timedelta(minutes=2))
    assert h1.highest_hint_level == HintLevel.H2
    assert [entry["level"] for entry in h1.hint_history] == ["H2", "H1"]
    assert h1.solution_revealed is False

    h4, sol_payload = reveal_solution(h1, now_utc=t0 + timedelta(minutes=3))
    assert h4.highest_hint_level == HintLevel.H4
    assert h4.solution_revealed is True
    assert sol_payload["solution_revealed"] is True

    submitted = h4.model_copy(update={"state": AttemptState.SUBMITTED})
    with pytest.raises(StateTransitionError):
        request_hint(submitted, HintLevel.H1, now_utc=t0 + timedelta(minutes=4))

    graded_practice = active.model_copy(update={"mode": AssistanceMode.PRACTICE, "state": AttemptState.GRADED})
    unlocked, unlock_payload = reveal_solution(graded_practice, after_submission=True, now_utc=t0 + timedelta(minutes=5))
    assert unlocked.solution_revealed is True
    assert unlock_payload["after_submission"] is True


def test_mastery_data_deleted_mandatory_rubric_and_conceptual_scope() -> None:
    cfg = ForgeConfig(learning=LearningConfig(bkt=BKTConfig(initial=0.80)))
    conceptual = _skill("s_concept", is_practical=False)
    practical = _skill("s_prac", is_practical=True)
    ex_c1 = _exercise("ec1", "s_concept", kind=ExerciseKind.SHORT_EXPLANATION, verification_kind=VerificationKind.RUBRIC_ONLY)
    ex_c2 = _exercise("ec2", "s_concept", kind=ExerciseKind.SHORT_EXPLANATION, verification_kind=VerificationKind.RUBRIC_ONLY)
    ex_man = _exercise("em1", "s_prac", kind=ExerciseKind.IMPLEMENTATION, verification_kind=VerificationKind.MANUAL_UNVERIFIED)
    ex_man2 = _exercise("em2", "s_prac", kind=ExerciseKind.IMPLEMENTATION, verification_kind=VerificationKind.MANUAL_UNVERIFIED)
    exercises = {e.exercise_version_id: e for e in (ex_c1, ex_c2, ex_man, ex_man2)}
    skills = {"s_concept": conceptual, "s_prac": practical}

    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=25)
    events = [
        # Conceptual skill achieves mastery without practical execution
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "ac1", "exercise_version_id": "ec1@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t0.isoformat(),
            idempotency_key="c1-s",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "ac1"},
            occurred_at=t0.isoformat(),
            idempotency_key="c1-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "gc1", "attempt_id": "ac1", "result": "pass", "correct": True},
            occurred_at=t0.isoformat(),
            idempotency_key="c1-g",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "ac2", "exercise_version_id": "ec2@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t1.isoformat(),
            idempotency_key="c2-s",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "ac2"},
            occurred_at=t1.isoformat(),
            idempotency_key="c2-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "gc2", "attempt_id": "ac2", "result": "pass", "correct": True},
            occurred_at=t1.isoformat(),
            idempotency_key="c2-g",
        ),
        # Practical skill with only MANUAL_UNVERIFIED passes does NOT get demonstrated
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "am1", "exercise_version_id": "em1@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t0.isoformat(),
            idempotency_key="m1-s",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "am1"},
            occurred_at=t0.isoformat(),
            idempotency_key="m1-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "gm1", "attempt_id": "am1", "result": "pass", "correct": True},
            occurred_at=t0.isoformat(),
            idempotency_key="m1-g",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "am2", "exercise_version_id": "em2@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t1.isoformat(),
            idempotency_key="m2-s",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "am2"},
            occurred_at=t1.isoformat(),
            idempotency_key="m2-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "gm2", "attempt_id": "am2", "result": "pass", "correct": True},
            occurred_at=t1.isoformat(),
            idempotency_key="m2-g",
        ),
    ]

    views, reviews = replay_learning_state(events, cfg, exercises, skills, now_utc=t1 + timedelta(hours=1))
    by_sid = {v.skill_id: v for v in views}
    assert by_sid["s_concept"].policy_state == MasteryLabel.INDEPENDENTLY_DEMONSTRATED
    assert by_sid["s_prac"].p >= cfg.learning.mastery_threshold
    assert by_sid["s_prac"].practical_verified is False
    assert by_sid["s_prac"].policy_state == MasteryLabel.PRACTICING

    # Effective display label returns REVIEW_DUE on/after due date, independent of mastery p.
    rev_concept = next(r for r in reviews if r.skill_id == "s_concept")
    assert rev_concept.due_local_date == "2026-01-02"
    assert effective_display_label(by_sid["s_concept"], rev_concept, date(2026, 1, 1)) == MasteryLabel.INDEPENDENTLY_DEMONSTRATED
    assert effective_display_label(by_sid["s_concept"], rev_concept, date(2026, 1, 2)) == MasteryLabel.REVIEW_DUE
    assert effective_display_label(by_sid["s_concept"], rev_concept, date(2026, 1, 3)) == MasteryLabel.REVIEW_DUE
    assert effective_display_label(None, None, date(2026, 1, 3)) == MasteryLabel.UNASSESSED

    # Unresolved mandatory rubric failure prevents demonstration even with passing items.
    ex_c3 = _exercise("ec3", "s_concept", kind=ExerciseKind.SHORT_EXPLANATION, verification_kind=VerificationKind.RUBRIC_ONLY)
    exercises["ec3@1"] = ex_c3
    rubric_blocked_events = [
        *events,
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "ac3", "exercise_version_id": "ec3@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=(t1 + timedelta(minutes=10)).isoformat(),
            idempotency_key="c3-s",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "ac3"},
            occurred_at=(t1 + timedelta(minutes=10)).isoformat(),
            idempotency_key="c3-sub",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={
                "grade_id": "gc3",
                "attempt_id": "ac3",
                "result": "pass",
                "correct": True,
                "evidence": [{"criterion_id": "security", "passed": False, "mandatory": True}],
            },
            occurred_at=(t1 + timedelta(minutes=10)).isoformat(),
            idempotency_key="c3-g",
        ),
    ]
    views_rubric, _ = replay_learning_state(rubric_blocked_events, cfg, exercises, skills, now_utc=t1 + timedelta(hours=1))
    concept_view = next(v for v in views_rubric if v.skill_id == "s_concept")
    assert concept_view.policy_state != MasteryLabel.INDEPENDENTLY_DEMONSTRATED

    # DataDeleted removes targeted skill and leaves others intact; learner scope clears all.
    deleted_events = [
        *events,
        DomainEvent(
            event_type=EventType.DATA_DELETED,
            learner_id="l1",
            payload={"scope": "skill", "skill_id": "s_prac"},
            occurred_at=(t1 + timedelta(hours=2)).isoformat(),
            idempotency_key="del-1",
        ),
    ]
    views_after, reviews_after = replay_learning_state(deleted_events, cfg, exercises, skills, now_utc=t1 + timedelta(hours=3))
    assert [v.skill_id for v in views_after] == ["s_concept"]
    assert [r.skill_id for r in reviews_after] == ["s_concept"]

    wiped_events = [
        *deleted_events,
        DomainEvent(
            event_type=EventType.DATA_DELETED,
            learner_id="l1",
            payload={"scope": "learner"},
            occurred_at=(t1 + timedelta(hours=4)).isoformat(),
            idempotency_key="del-all",
        ),
    ]
    views_wiped, reviews_wiped = replay_learning_state(wiped_events, cfg, exercises, skills, now_utc=t1 + timedelta(hours=5))
    assert views_wiped == []
    assert reviews_wiped == []


def test_replay_handles_conversion_solution_reveal_and_review_completed() -> None:
    cfg = ForgeConfig()
    skill = _skill("s1")
    ex1 = _exercise("ex1", "s1")
    ex2 = _exercise("ex2", "s1", kind=ExerciseKind.RECALL)
    exercises = {"ex1@1": ex1, "ex2@1": ex2}
    t0 = datetime(2026, 1, 1, 15, 0, tzinfo=UTC)

    events = [
        # Independent attempt explicitly converted to assisted does not update BKT
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a1", "exercise_version_id": "ex1@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=t0.isoformat(),
            idempotency_key="r1",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_CONVERTED_TO_ASSISTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=(t0 + timedelta(minutes=1)).isoformat(),
            idempotency_key="r2",
        ),
        DomainEvent(
            event_type=EventType.SOLUTION_REVEALED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=(t0 + timedelta(minutes=2)).isoformat(),
            idempotency_key="r3",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a1"},
            occurred_at=(t0 + timedelta(minutes=3)).isoformat(),
            idempotency_key="r4",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g1", "attempt_id": "a1", "result": "pass", "correct": True},
            occurred_at=(t0 + timedelta(minutes=3)).isoformat(),
            idempotency_key="r5",
        ),
        # Independent pass on ex2@1 initializes 1-day review, then ReviewCompleted advances once.
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="l1",
            payload={"attempt_id": "a2", "exercise_version_id": "ex2@1", "mode": "independent", "self_attestation": "independent"},
            occurred_at=(t0 + timedelta(hours=1)).isoformat(),
            idempotency_key="r6",
        ),
        DomainEvent(
            event_type=EventType.ATTEMPT_SUBMITTED,
            learner_id="l1",
            payload={"attempt_id": "a2"},
            occurred_at=(t0 + timedelta(hours=1, minutes=5)).isoformat(),
            idempotency_key="r7",
        ),
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="l1",
            payload={"grade_id": "g2", "attempt_id": "a2", "result": "pass", "correct": True},
            occurred_at=(t0 + timedelta(hours=1, minutes=5)).isoformat(),
            idempotency_key="r8",
        ),
        DomainEvent(
            event_type=EventType.REVIEW_COMPLETED,
            learner_id="l1",
            payload={"skill_id": "s1", "correct": True, "assisted": False},
            occurred_at=(t0 + timedelta(days=1, hours=2)).isoformat(),
            idempotency_key="r9",
        ),
    ]
    views, reviews = replay_learning_state(events, cfg, exercises, {"s1": skill}, now_utc=t0 + timedelta(days=2))
    assert views[0].evidence_ids == ["g2"]
    assert views[0].p == pytest.approx(0.648, abs=1e-6)
    assert len(reviews) == 1
    assert reviews[0].interval_index == 1
    assert reviews[0].due_local_date == "2026-01-05"


def test_evaluation_descriptive_metrics_empty_and_populated() -> None:
    empty = evaluate_learning_effectiveness([], [], {})
    assert empty.total_attempts == 0
    assert empty.independent_pass_rate.rate is None
    assert empty.independent_pass_rate.sample_size == 0
    assert "independent_pass_rate" in empty.missing_observations
    assert empty.limitations == DEFAULT_LIMITATIONS
    assert "causal" in empty.limitations.lower()

    ex_diag1 = _exercise("d1", "s1", kind=ExerciseKind.DIAGNOSTIC)
    ex_diag2 = _exercise("d2", "s1", kind=ExerciseKind.DIAGNOSTIC)
    ex_dbg = _exercise("dbg1", "s1", kind=ExerciseKind.DEBUGGING)
    ex_trn = _exercise("trn1", "s1", kind=ExerciseKind.TRANSFER)
    exercises = {e.exercise_version_id: e for e in (ex_diag1, ex_diag2, ex_dbg, ex_trn)}

    attempts = [
        Attempt(
            attempt_id="a1",
            learner_id="l1",
            exercise_version_id="d1@1",
            skill_id="s1",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.INDEPENDENT,
            assessment_kind="diagnostic",
            created_at="2026-01-01T10:00:00+00:00",
            submitted_at="2026-01-01T10:05:00+00:00",
            updated_at="2026-01-01T10:05:00+00:00",
        ),
        Attempt(
            attempt_id="a2",
            learner_id="l1",
            exercise_version_id="dbg1@1",
            skill_id="s1",
            mode=AssistanceMode.PRACTICE,
            is_assisted=True,
            highest_hint_level=HintLevel.H2,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.INDEPENDENT,
            created_at="2026-01-01T11:00:00+00:00",
            submitted_at="2026-01-01T11:10:00+00:00",
            updated_at="2026-01-01T11:10:00+00:00",
        ),
        Attempt(
            attempt_id="a3",
            learner_id="l1",
            exercise_version_id="trn1@1",
            skill_id="s1",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.INDEPENDENT,
            assessment_kind="delayed_review",
            created_at="2026-01-02T11:00:00+00:00",
            submitted_at="2026-01-02T11:08:00+00:00",
            updated_at="2026-01-02T11:08:00+00:00",
        ),
        Attempt(
            attempt_id="a4",
            learner_id="l1",
            exercise_version_id="d2@1",
            skill_id="s1",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.INDEPENDENT,
            assessment_kind="diagnostic",
            created_at="2026-01-03T10:00:00+00:00",
            submitted_at="2026-01-03T10:04:00+00:00",
            updated_at="2026-01-03T10:04:00+00:00",
        ),
    ]
    grades = [
        Grade(grade_id="g1-old", attempt_id="a1", rubric_version="1", result="pass", correct=True, created_at="2026-01-01T10:05:00+00:00"),
        Grade(grade_id="g1", attempt_id="a1", rubric_version="1", result="fail", correct=False, supersedes_grade_id="g1-old", created_at="2026-01-01T10:06:00+00:00"),
        Grade(grade_id="g2", attempt_id="a2", rubric_version="1", result="pass", correct=True, created_at="2026-01-01T11:10:00+00:00"),
        Grade(grade_id="g3", attempt_id="a3", rubric_version="1", result="pass", correct=True, created_at="2026-01-02T11:08:00+00:00"),
        Grade(grade_id="g4", attempt_id="a4", rubric_version="1", result="pass", correct=True, created_at="2026-01-03T10:04:00+00:00"),
    ]

    report = evaluate_learning_effectiveness(
        attempts,
        grades,
        exercises,
        self_reported_confidence={"s1": 0.7},
    )
    assert report.graded_attempts == 4
    assert report.content_versions == {"s1": [1]}
    assert report.baseline_diagnostic.sample_size == 1
    assert report.baseline_diagnostic.rate == pytest.approx(0.0)
    assert report.followup_diagnostic.sample_size == 1
    assert report.followup_diagnostic.rate == pytest.approx(1.0)
    assert report.hint_dependence.numerator == 1
    assert report.hint_dependence.sample_size == 4
    assert report.independent_pass_rate.numerator == 2
    assert report.independent_pass_rate.sample_size == 3
    assert report.delayed_recall.rate == pytest.approx(1.0)
    assert report.novel_transfer_pass_rate.rate == pytest.approx(1.0)
    assert report.self_reported_confidence == {"s1": 0.7}
    assert "time_to_correct_debug" in report.missing_observations
