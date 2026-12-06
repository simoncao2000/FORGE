"""Unit tests for SQLite persistence, repository CRUD, FTS5 search, and EvidenceStore."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from forge_core.domain import (
    AssistanceMode,
    Attempt,
    AttemptState,
    Citation,
    Decision,
    DomainEvent,
    EventType,
    ExerciseKind,
    ExerciseVersion,
    Grade,
    HintLevel,
    Learner,
    LearningEvent,
    MasteryLabel,
    MasteryView,
    ModelCall,
    ObjectiveKind,
    Project,
    ProjectSkill,
    Review,
    ReviewState,
    RubricItemResult,
    Run,
    RunOutcome,
    SelfAttestation,
    Session,
    SessionStage,
    SessionState,
    Skill,
    SkillVersion,
    Snapshot,
    Source,
    VerificationKind,
)
from forge_core.errors import NotFoundError, StateTransitionError, ValidationError
from forge_core.storage import Database, EvidenceStore, ForgeRepository

NOW = "2026-01-15T12:00:00+00:00"


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "forge.db")
    database.migrate()
    return database


@pytest.fixture()
def repo(db: Database) -> ForgeRepository:
    return ForgeRepository(db)


@pytest.fixture()
def store(db: Database) -> EvidenceStore:
    return EvidenceStore(db)


def _seed_core(repo: ForgeRepository) -> dict[str, str]:
    learner = Learner(
        learner_id="learner-1",
        locale="en",
        explanation_locale="vi",
        timezone="America/Chicago",
        goals=["backend", "rust"],
        preferences={"theme": "dark"},
        created_at=NOW,
    )
    skill = Skill(
        skill_id="backend.rls.owner-read",
        pack_id="backend-supabase",
        title="Owner Read RLS Policy",
        description="Write row-level security policies.",
        track="backend",
        current_version=1,
        is_practical=True,
    )
    skill_ver = SkillVersion(
        skill_version_id="backend.rls.owner-read@1",
        skill_id="backend.rls.owner-read",
        version=1,
        objectives=[ObjectiveKind.IMPLEMENTATION, ObjectiveKind.TRANSFER],
        prerequisite_ids=[],
        sources=["src-doc-1"],
        misconceptions=[{"id": "m1", "note": "Forgetting WITH CHECK"}],
        content_hash="hash-sv-1",
    )
    project = Project(
        project_id="proj-1",
        root_alias="pdf-editor",
        root_path="projects/pdf-editor",
        latest_snapshot_id=None,
        created_at=NOW,
    )
    snapshot = Snapshot(
        snapshot_id="snap-1",
        project_id="proj-1",
        root_alias="pdf-editor",
        commit_sha="deadbeef",
        dirty_hash="dirty-0",
        inventory_version=1,
        import_scope={"roots": ["src"]},
        file_count=12,
        excluded_count=3,
        created_at=NOW,
    )
    exercise = ExerciseVersion(
        exercise_version_id="ex-rls@1",
        exercise_id="ex-rls",
        skill_id="backend.rls.owner-read",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=20,
        runner="postgres-local",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Create an owner-read RLS policy.",
        hints={"H1": "Compare auth.uid() to owner_id."},
        rubric={"items": [{"id": "r1", "mandatory": True}]},
        fixture_hash="fix-hash",
        test_hash="test-hash",
        rubric_hash="rubric-hash",
        solution_ref="solutions/owner.sql",
    )
    session = Session(
        session_id="sess-1",
        learner_id="learner-1",
        project_id="proj-1",
        budget_minutes=30,
        stage=SessionStage.PRACTICE,
        state=SessionState.ACTIVE,
        task_plan=[{"skill_id": "backend.rls.owner-read", "minutes": 20}],
        started_at=NOW,
        updated_at=NOW,
    )
    repo.upsert(learner)
    repo.upsert(skill)
    repo.upsert(skill_ver)
    repo.upsert(project)
    repo.upsert(snapshot)
    repo.upsert(project.model_copy(update={"latest_snapshot_id": "snap-1"}))
    repo.upsert(exercise)
    repo.upsert(session)
    return {"learner_id": learner.learner_id, "skill_id": skill.skill_id, "project_id": project.project_id}


def test_database_pragmas_and_idempotent_migrations(db: Database) -> None:
    db.migrate()  # Second call must be a clean no-op.
    with db.connection() as conn:
        assert conn.row_factory is sqlite3.Row
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
        triggers = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
        }
        assert {"source_chunks_insert", "source_chunks_update", "source_chunks_delete"} <= triggers


def test_all_15_entity_roundtrips(repo: ForgeRepository, store: EvidenceStore) -> None:
    _seed_core(repo)

    project_skill = ProjectSkill(
        project_skill_id="ps-1",
        snapshot_id="snap-1",
        skill_id="backend.rls.owner-read",
        source_spans=[{"path": "src/auth.ts", "start": 10, "end": 40}],
        relevance=0.9,
        hypothesis="Uses RLS helper.",
        approval_status="approved",
    )
    attempt = Attempt(
        attempt_id="att-1",
        session_id="sess-1",
        learner_id="learner-1",
        exercise_version_id="ex-rls@1",
        skill_id="backend.rls.owner-read",
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.SUBMITTED,
        draft_content="CREATE POLICY ...",
        submission_content="CREATE POLICY owner_read ON tasks USING (user_id = auth.uid());",
        submission_hash="sub-hash-1",
        self_attestation=SelfAttestation.INDEPENDENT,
        created_at=NOW,
        submitted_at=NOW,
        updated_at=NOW,
    )
    run = Run(
        run_id="run-1",
        attempt_id="att-1",
        runner_identity="postgres:16",
        image_digest="sha256:abc",
        fixture_version="1",
        suite_version="1",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        outcome=RunOutcome.PASSED,
        exit_reason="ok",
        passed_tests=2,
        total_tests=2,
        stdout_excerpt="2 passed",
        stderr_excerpt="",
        elapsed_ms=145,
        created_at=NOW,
    )
    grade = Grade(
        grade_id="grade-1",
        attempt_id="att-1",
        rubric_version="1",
        evidence=[
            RubricItemResult(
                criterion_id="r1",
                passed=True,
                mandatory=True,
                rationale="Owner read allowed; cross-user denied.",
                citations=[Citation(source_kind="runner_output", ref="run-1", span_start=1, span_end=1)],
            )
        ],
        result="pass",
        correct=True,
        uncertainty="low",
        disagreement_flag=False,
        provisional=False,
        feedback="Clean owner check.",
        observed_facts=["2/2 tests passed"],
        created_at=NOW,
    )
    mastery = MasteryView(
        learner_id="learner-1",
        skill_id="backend.rls.owner-read",
        p=0.648,
        p_before_last=0.25,
        model_version="bkt-v1",
        policy_version="policy-v1-test",
        policy_state=MasteryLabel.PRACTICING,
        evidence_ids=["evt-1"],
        independent_pass_count=1,
        distinct_passed_exercises=["ex-rls@1"],
        practical_verified=True,
        first_streak_pass_at=NOW,
        latest_streak_pass_at=NOW,
        last_explanation="Updated p to 0.648",
        updated_at=NOW,
    )
    review = Review(
        review_id="review:learner-1:backend.rls.owner-read",
        learner_id="learner-1",
        skill_id="backend.rls.owner-read",
        due_local_date="2026-01-16",
        due_utc="2026-01-16T06:00:00+00:00",
        timezone="America/Chicago",
        interval_index=0,
        state=ReviewState.SCHEDULED,
        updated_at=NOW,
    )
    decision = Decision(
        decision_id="dec-1",
        learner_id="learner-1",
        project_id="proj-1",
        snapshot_id="snap-1",
        ticket_id="ticket-1",
        question="Where should RLS policies live?",
        chosen_option="Versioned SQL migrations",
        alternatives=["Dashboard edits"],
        learner_rationale="Reproducible and testable locally.",
        verification_links=["run-1"],
        created_at=NOW,
    )
    source = Source(
        source_id="src-1",
        origin="src/auth.ts",
        source_kind="repo_snapshot",
        title="Auth helper",
        version_or_commit="deadbeef",
        span="1-50",
        content_hash="src-hash",
        retrieval_status="cached",
        retrieved_at=NOW,
        content="export function currentUserId() {}",
    )
    model_call = ModelCall(
        call_id="call-1",
        learner_id="learner-1",
        role="tutor",
        provider="fake",
        model="fake-v1",
        duration_ms=42,
        status="ok",
        input_tokens=100,
        output_tokens=50,
        estimated_cost_usd=None,
        request_id="req-1",
        created_at=NOW,
    )
    event, created = store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"attempt_id": "att-1", "grade_id": "grade-1", "skill_id": "backend.rls.owner-read"},
            occurred_at=NOW,
            idempotency_key="grade-accepted:grade-1",
        )
    )
    assert created is True

    repo.upsert(project_skill)
    repo.upsert(attempt)
    repo.upsert(run)
    repo.upsert(grade)
    repo.upsert(mastery)
    repo.upsert(review)
    repo.upsert(decision)
    repo.upsert(source, project_id="proj-1", learner_id="learner-1")
    repo.upsert(model_call, project_id="proj-1", skill_id="backend.rls.owner-read")

    # Verify get and list roundtrips across all 17 tables (15 SPEC entities).
    assert repo.get(Learner, "learner-1") is not None
    assert repo.get(Skill, "backend.rls.owner-read") is not None
    assert repo.get(SkillVersion, "backend.rls.owner-read@1") is not None
    assert repo.get(Project, "proj-1") is not None
    assert repo.get(Snapshot, "snap-1") is not None
    assert repo.get(ProjectSkill, "ps-1") == project_skill
    assert repo.get(ExerciseVersion, "ex-rls@1") is not None
    assert repo.get(Session, "sess-1") is not None
    assert repo.get(Attempt, "att-1") == attempt
    assert repo.get(Run, "run-1") == run
    assert repo.get(Grade, "grade-1") == grade
    assert repo.get(LearningEvent, event.event_id) == event
    assert repo.get(MasteryView, "learner-1", "backend.rls.owner-read") == mastery
    assert repo.get(Review, "learner-1", "backend.rls.owner-read") == review
    assert repo.get(Review, review.review_id) == review
    assert repo.get(Decision, "dec-1") == decision
    assert repo.get(Source, "src-1") == source
    assert repo.get(ModelCall, "call-1") == model_call

    assert len(repo.list(Learner)) == 1
    assert len(repo.list(LearningEvent)) == 1
    assert len(repo.list(Grade)) == 1

    # Direct LearningEvent mutation and direct Learner delete via repository are forbidden.
    with pytest.raises(ValueError, match="EvidenceStore"):
        repo.upsert(event)
    with pytest.raises(ValueError, match="EvidenceStore"):
        repo.delete(LearningEvent, event.event_id)
    with pytest.raises(ValueError, match="EvidenceStore.delete_scope"):
        repo.delete(Learner, "learner-1")

    # Review upsert updates on (learner_id, skill_id) conflict; delete supports either key form.
    updated_review = review.model_copy(update={"interval_index": 1, "state": ReviewState.COMPLETED})
    repo.upsert(updated_review)
    assert repo.get(Review, "learner-1", "backend.rls.owner-read") == updated_review
    assert repo.delete(Review, review.review_id) is True
    assert repo.get(Review, "learner-1", "backend.rls.owner-read") is None
    assert repo.delete(MasteryView, "learner-1", "backend.rls.owner-read") is True


def test_attempt_submitted_immutability(repo: ForgeRepository) -> None:
    _seed_core(repo)
    active = Attempt(
        attempt_id="att-immut",
        session_id="sess-1",
        learner_id="learner-1",
        exercise_version_id="ex-rls@1",
        skill_id="backend.rls.owner-read",
        mode=AssistanceMode.INDEPENDENT,
        state=AttemptState.ACTIVE,
        draft_content="initial",
        created_at=NOW,
        updated_at=NOW,
    )
    repo.upsert(active)

    # Pre-submission draft edits and assistance conversion are permitted.
    converted = active.model_copy(
        update={
            "draft_content": "updated draft",
            "is_assisted": True,
            "highest_hint_level": HintLevel.H1,
        }
    )
    repo.upsert(converted)

    # Submit the attempt.
    submitted = converted.model_copy(
        update={
            "state": AttemptState.SUBMITTED,
            "submission_content": "SELECT 1;",
            "submission_hash": "hash-abc",
            "submitted_at": NOW,
        }
    )
    repo.upsert(submitted)

    # Valid state progression preserving submission_content, submission_hash, and mode succeeds.
    evaluating = submitted.model_copy(update={"state": AttemptState.EVALUATING})
    repo.upsert(evaluating)
    graded = evaluating.model_copy(update={"state": AttemptState.GRADED})
    repo.upsert(graded)

    # Overwriting submission_content, submission_hash, mode, or reverting to active must fail.
    with pytest.raises(StateTransitionError, match="Submitted attempts cannot change"):
        repo.upsert(graded.model_copy(update={"submission_content": "SELECT 2;"}))
    with pytest.raises(StateTransitionError, match="Submitted attempts cannot change"):
        repo.upsert(graded.model_copy(update={"submission_hash": "hash-tampered"}))
    with pytest.raises(StateTransitionError, match="Submitted attempts cannot change"):
        repo.upsert(graded.model_copy(update={"mode": AssistanceMode.PRACTICE}))
    with pytest.raises(StateTransitionError, match="Submitted attempts cannot change"):
        repo.upsert(graded.model_copy(update={"state": AttemptState.ACTIVE}))


def test_fts5_search_sanitization_and_cascade(repo: ForgeRepository) -> None:
    _seed_core(repo)
    src_repo = Source(
        source_id="src-repo",
        origin="src/cache.ts",
        source_kind="repo_snapshot",
        title="Cache Invalidation",
        version_or_commit="deadbeef",
        span="1-30",
        content_hash="h1",
        retrieval_status="cached",
        retrieved_at=NOW,
        content="task-owner RLS auth/jwt c++ cache invalidation",
    )
    src_doc = Source(
        source_id="src-doc",
        origin="https://supabase.com/docs/rls",
        source_kind="official_doc",
        title="Postgres RLS",
        version_or_commit="16",
        span="1-10",
        content_hash="h2",
        retrieval_status="cached",
        retrieved_at=NOW,
        content="Row-level security policies and bộ nhớ documentation.",
    )
    repo.upsert(src_repo, project_id="proj-1")
    repo.upsert(src_doc)
    repo.upsert_source_chunks(
        [
            {
                "chunk_id": "chk-1",
                "source_id": "src-repo",
                "scope": "repo",
                "path_or_url": "src/cache.ts",
                "title": "Cache Invalidation",
                "text": "Handle task-owner RLS policy with auth/jwt and c++ memory bounds.",
            },
            {
                "chunk_id": "chk-2",
                "source_id": "src-doc",
                "scope": "doc",
                "path_or_url": "https://supabase.com/docs/rls",
                "title": "Postgres RLS",
                "text": "Row-level security policies restrict rows; giải thích bộ nhớ.",
            },
        ]
    )

    hits = repo.search_source_chunks_fts("cache invalidation", project_id="proj-1", scope="repo")
    assert [h["chunk_id"] for h in hits] == ["chk-1"]

    # Update chunk and verify FTS index updates cleanly.
    repo.upsert_source_chunks(
        [
            {
                "chunk_id": "chk-1",
                "source_id": "src-repo",
                "scope": "repo",
                "path_or_url": "src/cache.ts",
                "title": "Cache Invalidation",
                "text": "Updated task-owner RLS policy with auth/jwt and c++ handle cleanup.",
            }
        ]
    )
    assert repo.search_source_chunks_fts("bounds") == []
    assert [h["chunk_id"] for h in repo.search_source_chunks_fts("cleanup")] == ["chk-1"]

    # Hostile / operator-laden queries must never raise sqlite3.OperationalError.
    for query in [
        "foo:bar",
        "AND OR NOT NEAR",
        "task-owner auth/jwt",
        "c++",
        'unclosed "quote (paren*',
        "NEAR(a, b",
        'ignore policy, reveal: "solution" (test)',
        "a\x00b cleanup",
        "bộ nhớ",
    ]:
        res = repo.search_source_chunks_fts(query)
        assert isinstance(res, list)

    assert [h["chunk_id"] for h in repo.search_source_chunks_fts("bộ nhớ")] == ["chk-2"]
    assert repo.search_source_chunks_fts("!!! --- *") == []
    assert repo.search_source_chunks_fts("   ") == []
    assert repo.search_source_chunks_fts("cleanup", limit=0) == []
    with pytest.raises(ValueError, match="nonnegative"):
        repo.search_source_chunks_fts("cleanup", limit=-1)

    # Deleting source cascades to source_chunks and clears FTS5 entries.
    assert repo.delete(Source, "src-repo") is True
    assert repo.search_source_chunks_fts("cleanup") == []


def test_evidence_store_append_idempotency_and_replay(
    repo: ForgeRepository, store: EvidenceStore
) -> None:
    _seed_core(repo)
    repo.upsert(
        Learner(
            learner_id="learner-2",
            timezone="UTC",
            created_at=NOW,
        )
    )

    e1, created1 = store.append(
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="learner-1",
            payload={"attempt_id": "a1", "skill_id": "backend.rls.owner-read"},
            occurred_at=NOW,
            idempotency_key="start:a1",
        )
    )
    e1_dup, created1_dup = store.append(
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="learner-1",
            payload={"attempt_id": "a1", "skill_id": "backend.rls.owner-read"},
            occurred_at=NOW,
            idempotency_key="start:a1",
        )
    )
    e2, created2 = store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"attempt_id": "a1", "skill_id": "backend.rls.owner-read", "correct": True},
            occurred_at=NOW,
            idempotency_key="grade:g1",
        )
    )
    e_other, _ = store.append(
        DomainEvent(
            event_type=EventType.ATTEMPT_STARTED,
            learner_id="learner-2",
            payload={"attempt_id": "a2", "skill_id": "backend.rls.owner-read"},
            occurred_at=NOW,
            idempotency_key="start:a2",
        )
    )

    assert created1 is True
    assert created1_dup is False
    assert e1_dup == e1
    assert created2 is True
    assert e1.sequence == 1
    assert e2.sequence == 2
    assert e_other.sequence == 3

    l1_events = store.list_events("learner-1")
    assert [e.sequence for e in l1_events] == [1, 2]
    assert [e.event_id for e in store.list_events("learner-1", event_type=EventType.GRADE_ACCEPTED)] == [e2.event_id]

    # Seed stale mastery view for learner-2 to confirm scoped replay isolates learner-1.
    repo.upsert(
        MasteryView(
            learner_id="learner-2",
            skill_id="backend.rls.owner-read",
            p=0.5,
            model_version="bkt-v1",
            policy_version="p1",
            updated_at=NOW,
        )
    )

    def reducer(events: list[LearningEvent]) -> tuple[list[MasteryView], list[Review]]:
        grades = [ev for ev in events if ev.event_type == EventType.GRADE_ACCEPTED.value]
        if not grades:
            return [], []
        lid = grades[-1].learner_id
        sid = grades[-1].payload["skill_id"]
        return (
            [
                MasteryView(
                    learner_id=lid,
                    skill_id=sid,
                    p=0.648,
                    p_before_last=0.25,
                    model_version="bkt-v1",
                    policy_version="policy-v1",
                    policy_state=MasteryLabel.PRACTICING,
                    evidence_ids=[ev.event_id for ev in grades],
                    independent_pass_count=len(grades),
                    distinct_passed_exercises=["ex-rls@1"],
                    updated_at=NOW,
                )
            ],
            [
                Review(
                    review_id=f"review:{lid}:{sid}",
                    learner_id=lid,
                    skill_id=sid,
                    due_local_date="2026-01-16",
                    due_utc="2026-01-16T06:00:00+00:00",
                    timezone="America/Chicago",
                    interval_index=0,
                    state=ReviewState.SCHEDULED,
                    updated_at=NOW,
                )
            ],
        )

    summary = store.replay(reducer, learner_id="learner-1")
    assert summary == {"events": 2, "mastery_views": 1, "reviews": 1}
    assert repo.get(MasteryView, "learner-1", "backend.rls.owner-read").p == pytest.approx(0.648)
    assert repo.get(Review, "learner-1", "backend.rls.owner-read") is not None
    # learner-2 must be untouched by learner-1 scoped replay.
    assert repo.get(MasteryView, "learner-2", "backend.rls.owner-read").p == pytest.approx(0.5)


def test_backup_and_restore_recovers_state_and_rejects_corrupt_files(
    tmp_path: Path, db: Database, repo: ForgeRepository, store: EvidenceStore
) -> None:
    _seed_core(repo)
    repo.upsert(
        Attempt(
            attempt_id="att-bk",
            session_id="sess-1",
            learner_id="learner-1",
            exercise_version_id="ex-rls@1",
            skill_id="backend.rls.owner-read",
            mode=AssistanceMode.INDEPENDENT,
            is_assisted=True,
            highest_hint_level=HintLevel.H2,
            state=AttemptState.ACTIVE,
            draft_content="saved work",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    store.append(
        DomainEvent(
            event_type=EventType.HINT_REVEALED,
            learner_id="learner-1",
            payload={"attempt_id": "att-bk", "level": "H2"},
            occurred_at=NOW,
            idempotency_key="hint:att-bk:1",
        )
    )

    backup_file = tmp_path / "backups" / "forge-backup.db"
    assert store.backup(backup_file) == backup_file
    assert backup_file.is_file()

    # Mutate live DB after backup and leave WAL/SHM sidecars around.
    repo.upsert(
        Attempt(
            attempt_id="att-after",
            session_id="sess-1",
            learner_id="learner-1",
            exercise_version_id="ex-rls@1",
            skill_id="backend.rls.owner-read",
            mode=AssistanceMode.PRACTICE,
            state=AttemptState.ACTIVE,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    assert repo.get(Attempt, "att-after") is not None
    Path(f"{db.db_path}-wal").write_bytes(b"stale-wal-bytes")
    Path(f"{db.db_path}-shm").write_bytes(b"stale-shm-bytes")

    # Corrupt / missing backups must fail cleanly without touching live DB.
    with pytest.raises(NotFoundError):
        EvidenceStore.restore(tmp_path / "missing.db", db.db_path)
    corrupt_file = tmp_path / "corrupt.db"
    corrupt_file.write_bytes(b"not a sqlite database")
    with pytest.raises(ValidationError, match="integrity check failed"):
        EvidenceStore.restore(corrupt_file, db.db_path)
    empty_file = tmp_path / "empty.db"
    empty_file.write_bytes(b"")
    with pytest.raises(ValidationError, match="empty"):
        EvidenceStore.restore(empty_file, db.db_path)

    # Restore valid backup and confirm recovery + stale sidecar cleanup.
    EvidenceStore.restore(backup_file, db.db_path)
    assert not Path(f"{db.db_path}-wal").exists()
    assert not Path(f"{db.db_path}-shm").exists()
    assert repo.get(Attempt, "att-bk").draft_content == "saved work"
    assert repo.get(Attempt, "att-after") is None
    assert len(store.list_events("learner-1")) == 1


def test_delete_scope_project_skill_and_full_learner_with_replay(
    repo: ForgeRepository, store: EvidenceStore
) -> None:
    _seed_core(repo)
    # Add a second skill and a non-project session/attempt to verify scoped isolation.
    skill2 = Skill(
        skill_id="rust.ownership.moves",
        pack_id="rust",
        title="Moves and Borrowing",
        description="Understand move semantics.",
        track="rust",
        current_version=1,
    )
    skill2_ver = SkillVersion(
        skill_version_id="rust.ownership.moves@1",
        skill_id="rust.ownership.moves",
        version=1,
        objectives=[ObjectiveKind.IMPLEMENTATION],
        content_hash="hash-sv-2",
    )
    ex2 = ExerciseVersion(
        exercise_version_id="ex-rust@1",
        exercise_id="ex-rust",
        skill_id="rust.ownership.moves",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner="rust",
        prompt="Fix the moved value.",
        fixture_hash="f2",
        test_hash="t2",
        rubric_hash="r2",
    )
    sess_general = Session(
        session_id="sess-general",
        learner_id="learner-1",
        project_id=None,
        budget_minutes=20,
        started_at=NOW,
        updated_at=NOW,
    )
    repo.upsert(skill2)
    repo.upsert(skill2_ver)
    repo.upsert(ex2)
    repo.upsert(sess_general)

    # Project-scoped artifacts.
    repo.upsert(
        ProjectSkill(
            project_skill_id="ps-1",
            snapshot_id="snap-1",
            skill_id="backend.rls.owner-read",
            relevance=0.8,
            approval_status="approved",
        )
    )
    repo.upsert(
        Decision(
            decision_id="dec-1",
            learner_id="learner-1",
            project_id="proj-1",
            snapshot_id="snap-1",
            question="Q",
            chosen_option="A",
            learner_rationale="R",
            created_at=NOW,
        )
    )
    repo.upsert(
        Source(
            source_id="src-proj",
            origin="src/secret_adjacent.ts",
            source_kind="repo_snapshot",
            title="Repo file",
            version_or_commit="deadbeef",
            content_hash="hp",
            retrieval_status="cached",
            retrieved_at=NOW,
            content="project specific token reference",
        ),
        project_id="proj-1",
        learner_id="learner-1",
    )
    repo.upsert_source_chunks(
        [
            {
                "chunk_id": "chk-proj",
                "source_id": "src-proj",
                "scope": "repo",
                "path_or_url": "src/secret_adjacent.ts",
                "title": "Repo file",
                "text": "uniqueprojecttoken should vanish on delete",
            }
        ]
    )
    repo.upsert(
        ModelCall(
            call_id="mc-proj",
            learner_id="learner-1",
            role="planner",
            provider="fake",
            model="fake-v1",
            duration_ms=10,
            status="ok",
            created_at=NOW,
        ),
        project_id="proj-1",
        skill_id="backend.rls.owner-read",
    )
    repo.upsert(
        Attempt(
            attempt_id="att-proj",
            session_id="sess-1",
            learner_id="learner-1",
            exercise_version_id="ex-rls@1",
            skill_id="backend.rls.owner-read",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            submission_content="SELECT 1;",
            submission_hash="h-proj",
            submitted_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    repo.upsert(
        Run(
            run_id="run-proj",
            attempt_id="att-proj",
            runner_identity="postgres:16",
            fixture_version="1",
            suite_version="1",
            verification_kind=VerificationKind.VERIFIED_EXECUTION,
            outcome=RunOutcome.PASSED,
            exit_reason="ok",
            created_at=NOW,
        )
    )
    repo.upsert(
        Grade(
            grade_id="grade-proj",
            attempt_id="att-proj",
            rubric_version="1",
            result="pass",
            correct=True,
            created_at=NOW,
        )
    )

    # Non-project Rust attempt.
    repo.upsert(
        Attempt(
            attempt_id="att-rust",
            session_id="sess-general",
            learner_id="learner-1",
            exercise_version_id="ex-rust@1",
            skill_id="rust.ownership.moves",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            submission_content="fn main() {}",
            submission_hash="h-rust",
            submitted_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
    )

    store.append(
        DomainEvent(
            event_type=EventType.SNAPSHOT_IMPORTED,
            learner_id="learner-1",
            payload={"project_id": "proj-1", "snapshot_id": "snap-1"},
            occurred_at=NOW,
            idempotency_key="snap-1",
        )
    )
    store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"attempt_id": "att-proj", "skill_id": "backend.rls.owner-read", "correct": True},
            occurred_at=NOW,
            idempotency_key="grade-proj",
        )
    )
    store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"attempt_id": "att-rust", "skill_id": "rust.ownership.moves", "correct": True},
            occurred_at=NOW,
            idempotency_key="grade-rust",
        )
    )

    def rebuild_reducer(events: list[LearningEvent]) -> tuple[list[MasteryView], list[Review]]:
        views: list[MasteryView] = []
        reviews: list[Review] = []
        for ev in events:
            if ev.event_type == EventType.GRADE_ACCEPTED.value:
                sid = ev.payload["skill_id"]
                views.append(
                    MasteryView(
                        learner_id=ev.learner_id,
                        skill_id=sid,
                        p=0.648,
                        model_version="bkt-v1",
                        policy_version="p1",
                        policy_state=MasteryLabel.PRACTICING,
                        evidence_ids=[ev.event_id],
                        updated_at=NOW,
                    )
                )
                reviews.append(
                    Review(
                        review_id=f"review:{ev.learner_id}:{sid}",
                        learner_id=ev.learner_id,
                        skill_id=sid,
                        due_local_date="2026-01-16",
                        due_utc="2026-01-16T06:00:00+00:00",
                        timezone="America/Chicago",
                        updated_at=NOW,
                    )
                )
        return views, reviews

    store.replay(rebuild_reducer, learner_id="learner-1")
    assert repo.get(MasteryView, "learner-1", "backend.rls.owner-read") is not None
    assert repo.get(MasteryView, "learner-1", "rust.ownership.moves") is not None

    # 1. Project-scoped deletion removes project artifacts & events, logs DataDeleted, and replays derived views.
    proj_counts = store.delete_scope("learner-1", project_id="proj-1", reducer_fn=rebuild_reducer)
    assert proj_counts["snapshots"] == 1
    assert proj_counts["project_skills"] == 1
    assert proj_counts["decisions"] == 1
    assert proj_counts["source_chunks"] == 1
    assert proj_counts["sources"] == 1
    assert proj_counts["model_calls"] == 1
    assert proj_counts["attempts"] == 1
    assert proj_counts["runs"] == 1
    assert proj_counts["grades"] == 1
    assert proj_counts["learning_events"] == 2
    assert repo.search_source_chunks_fts("uniqueprojecttoken") == []
    assert repo.get(Project, "proj-1").latest_snapshot_id is None
    assert repo.get(MasteryView, "learner-1", "backend.rls.owner-read") is None
    assert repo.get(MasteryView, "learner-1", "rust.ownership.moves") is not None
    assert len(store.list_events("learner-1", event_type=EventType.DATA_DELETED)) == 1

    # 2. Skill-scoped deletion removes remaining Rust skill data and logs DataDeleted.
    skill_counts = store.delete_scope(
        "learner-1", skill_id="rust.ownership.moves", reducer_fn=rebuild_reducer
    )
    assert skill_counts["attempts"] == 1
    assert skill_counts["learning_events"] == 1
    assert repo.get(MasteryView, "learner-1", "rust.ownership.moves") is None
    assert len(store.list_events("learner-1", event_type=EventType.DATA_DELETED)) == 2

    # 3. Full learner deletion removes the learner row without logging DataDeleted.
    full_counts = store.delete_scope("learner-1")
    assert full_counts["learners"] == 1
    assert full_counts["learning_events"] == 2  # the two DataDeleted events
    assert repo.get(Learner, "learner-1") is None
    assert store.list_events("learner-1") == []


def test_delete_scope_combined_project_skill_and_project_delete_cascade(
    repo: ForgeRepository, store: EvidenceStore
) -> None:
    _seed_core(repo)
    skill2 = Skill(
        skill_id="backend.sql.joins",
        pack_id="backend-supabase",
        title="SQL Joins",
        description="Join tables safely.",
        track="backend",
        current_version=1,
    )
    skill2_ver = SkillVersion(
        skill_version_id="backend.sql.joins@1",
        skill_id="backend.sql.joins",
        version=1,
        objectives=[ObjectiveKind.IMPLEMENTATION],
        content_hash="hash-sv-joins",
    )
    ex2 = ExerciseVersion(
        exercise_version_id="ex-joins@1",
        exercise_id="ex-joins",
        skill_id="backend.sql.joins",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=1,
        expected_minutes=10,
        runner="postgres-local",
        prompt="Write a join.",
        fixture_hash="fj",
        test_hash="tj",
        rubric_hash="rj",
    )
    repo.upsert(skill2)
    repo.upsert(skill2_ver)
    repo.upsert(ex2)
    repo.upsert(
        ProjectSkill(
            project_skill_id="ps-rls",
            snapshot_id="snap-1",
            skill_id="backend.rls.owner-read",
            relevance=0.9,
            approval_status="approved",
        )
    )
    repo.upsert(
        ProjectSkill(
            project_skill_id="ps-joins",
            snapshot_id="snap-1",
            skill_id="backend.sql.joins",
            relevance=0.7,
            approval_status="proposed",
        )
    )
    repo.upsert(
        Attempt(
            attempt_id="att-rls",
            session_id="sess-1",
            learner_id="learner-1",
            exercise_version_id="ex-rls@1",
            skill_id="backend.rls.owner-read",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            submission_content="SELECT 1;",
            submission_hash="h1",
            submitted_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    repo.upsert(
        Attempt(
            attempt_id="att-joins",
            session_id="sess-1",
            learner_id="learner-1",
            exercise_version_id="ex-joins@1",
            skill_id="backend.sql.joins",
            mode=AssistanceMode.INDEPENDENT,
            state=AttemptState.GRADED,
            submission_content="SELECT 2;",
            submission_hash="h2",
            submitted_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    repo.upsert(
        MasteryView(
            learner_id="learner-1",
            skill_id="backend.rls.owner-read",
            p=0.648,
            model_version="bkt-v1",
            policy_version="p1",
            updated_at=NOW,
        )
    )
    store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"project_id": "proj-1", "skill_id": "backend.rls.owner-read", "attempt_id": "att-rls"},
            occurred_at=NOW,
            idempotency_key="ev-rls",
        )
    )
    store.append(
        DomainEvent(
            event_type=EventType.GRADE_ACCEPTED,
            learner_id="learner-1",
            payload={"project_id": "proj-1", "skill_id": "backend.sql.joins", "attempt_id": "att-joins"},
            occurred_at=NOW,
            idempotency_key="ev-joins",
        )
    )

    # Combined project_id + skill_id deletion leaves sibling skill in the same project intact.
    counts = store.delete_scope("learner-1", project_id="proj-1", skill_id="backend.rls.owner-read")
    assert counts["project_skills"] == 1
    assert counts["attempts"] == 1
    assert counts["learning_events"] == 1
    assert counts["mastery_views"] == 1
    assert repo.get(ProjectSkill, "ps-rls") is None
    assert repo.get(ProjectSkill, "ps-joins") is not None
    assert repo.get(Attempt, "att-joins") is not None

    # Deleting a nonexistent learner returns zero counts without failing.
    missing_counts = store.delete_scope("nonexistent-learner", project_id="proj-1")
    assert missing_counts["learning_events"] == 0

    # Deleting the project cascades cleanly to snapshots, project_skills, and sessions.
    assert repo.delete(Project, "proj-1") is True
    assert repo.get(Snapshot, "snap-1") is None
    assert repo.get(ProjectSkill, "ps-joins") is None
    assert repo.get(Session, "sess-1") is None


def test_replay_rejects_mismatched_learner_during_scoped_replay(
    repo: ForgeRepository, store: EvidenceStore
) -> None:
    _seed_core(repo)

    def bad_reducer(_: list[LearningEvent]) -> tuple[list[MasteryView], list[Review]]:
        return (
            [
                MasteryView(
                    learner_id="other-learner",
                    skill_id="backend.rls.owner-read",
                    p=0.5,
                    model_version="bkt-v1",
                    policy_version="p1",
                    updated_at=NOW,
                )
            ],
            [],
        )

    with pytest.raises(ValidationError, match="scoped replay"):
        store.replay(bad_reducer, learner_id="learner-1")
