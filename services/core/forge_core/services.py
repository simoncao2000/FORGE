"""Unified application service wiring FORGE domain, storage, learning, runner, and export."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import platform
import re
import shutil
import sqlite3
import threading
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from forge_core.config import (
    ForgeConfig,
    _check_no_embedded_secrets,
    default_config_path,
    get_forge_home,
    load_config,
    resolve_repo_root,
    save_config,
)
from forge_core.domain import models
from forge_core.domain.events import DomainEvent, EventType
from forge_core.domain.models import (
    AGENT_EVIDENCE_SOURCES,
    AssistanceMode,
    AttemptState,
    ContentOrigin,
    ExerciseKind,
    HintLevel,
    LearningObjective,
    MasteryLabel,
    ObjectiveKind,
    ReviewState,
    RunOutcome,
    SelfAttestation,
    SessionStage,
    SessionState,
    VerificationKind,
)
from forge_core.domain.state_machines import (
    ensure_attempt_editable,
    transition_attempt_state,
    transition_session_stage,
)
from forge_core.errors import (
    ExecutionUnavailableError,
    NotFoundError,
    StateTransitionError,
    ValidationError,
)
from forge_core.export.portfolio import export_portfolio_evidence
from forge_core.learning.assistance import request_hint as apply_hint_request
from forge_core.learning.bkt import is_bkt_eligible
from forge_core.learning.evaluation import evaluate_learning_effectiveness
from forge_core.learning.graph import (
    CurriculumGraph,
    build_curriculum_graph,
    compute_content_hash,
    validate_prerequisite_edge,
)
from forge_core.learning.mastery import effective_display_label, replay_learning_state
from forge_core.learning.ml_lab import run_ml_learning_lab
from forge_core.learning.scheduler import Scheduler, _zone, review_date, schedule_review
from forge_core.projects.indexer import detect_stale_snapshot, import_project_snapshot
from forge_core.projects.workflow import (
    approve_project_skill as mark_project_skill_approval,
    generate_handoff_markdown,
    import_commit_diff,
    propose_project_skills,
)
from forge_core.retrieval.source_index import SourceIndex
from forge_core.runner.controller import (
    MAX_SUBMISSION_BYTES,
    MAX_SUBMISSION_FILES,
    TrustedTestController,
    resolve_trusted_template,
    validate_relative_path,
)
from forge_core.runner.isolation import check_isolation
from forge_core.runner.postgres_runner import PostgresRLSRunner
from forge_core.runner.quarantine import validate_exercise_quarantine
from forge_core.storage.db import Database
from forge_core.storage.evidence_store import EvidenceStore, ReplayReducer
from forge_core.storage.repositories import ForgeRepository, _record, _upsert

DEFAULT_LEARNER_ID = "learner-default"

CALIBRATION_DISCLAIMER = (
    "BKT mastery estimate p and the 0.85 policy threshold are heuristic local indicators, "
    "not scientifically calibrated probabilities of real-world competency."
)


AGENT_CLIENT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
MAX_CONTEXT_SUMMARY_CHARS = 4000
MAX_PROPOSAL_TEXT_CHARS = 8000
MAX_PROPOSAL_CRITERIA = 50
MAX_EXERCISE_PROMPT_CHARS = 8000
MAX_SKILL_TITLE_CHARS = 200
MAX_SKILL_DESC_CHARS = 2000
MAX_TRACK_CHARS = 120
MAX_SOURCES_PER_SKILL = 20
MAX_MISCONCEPTIONS_PER_SKILL = 20
MAX_TEST_CASES = 100
MAX_TEST_CASE_BYTES = 64 * 1024
MAX_FILE_ALLOWLIST_ENTRIES = 32
MAX_OBJECTIVES = 50
MAX_DECISION_TEXT_CHARS = 2000
MAX_DECISION_RATIONALE_CHARS = 8000
MAX_DECISION_ALTERNATIVES = 20
MAX_DECISION_LINKS = 50
MAX_ALIAS_CHARS = 120
MAX_TICKET_CHARS = 8000
MAX_SUBMISSION_KEY_CHARS = 256
VALID_ASSESSMENT_KINDS = frozenset({"diagnostic", "practice", "delayed_review", "interview"})

_TEMPLATE_VERIFICATION_KIND: dict[str, VerificationKind] = {
    "manual": VerificationKind.RUBRIC_ONLY,
    "python_blackbox": VerificationKind.VERIFIED_EXECUTION,
    "ts_blackbox": VerificationKind.VERIFIED_EXECUTION,
    "rust_blackbox": VerificationKind.VERIFIED_EXECUTION,
    "postgres_rls": VerificationKind.VERIFIED_EXECUTION,
    "aws_sim": VerificationKind.SIMULATED_ENVIRONMENT,
    "pdfium_sim": VerificationKind.SIMULATED_ENVIRONMENT,
    "pdfium_real": VerificationKind.REAL_LIBRARY_EXECUTION,
}

_SUBMITTED_STATES = (AttemptState.GRADED, AttemptState.EVALUATION_FAILED)


M = TypeVar("M", bound=BaseModel)


DOWNGRADED_LEGACY_STATUS = "downgraded_legacy"
_EXECUTABLE_KINDS = frozenset({ExerciseKind.IMPLEMENTATION, ExerciseKind.DEBUGGING, ExerciseKind.CODE_COMPLETION})


def _is_downgraded_legacy(exercise: models.ExerciseVersion) -> bool:
    """Legacy executable exercises that migration 008 downgraded to manual (ADR 004): never recommended."""
    return exercise.quarantine_status == DOWNGRADED_LEGACY_STATUS


def _schedulable_exercises(exercises: Mapping[str, models.ExerciseVersion]) -> dict[str, models.ExerciseVersion]:
    """Exercises the scheduler may recommend; downgraded ones stay resolvable for open attempts."""
    return {evid: ex for evid, ex in exercises.items() if not _is_downgraded_legacy(ex)}


def _normalize_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).rstrip("\n")


def _equals_starter(files: Mapping[str, str], starter: Mapping[str, str]) -> bool:
    """True when every submitted file equals its starter, ignoring line endings and trailing whitespace."""
    return bool(files) and all(
        path in starter and _normalize_text(content) == _normalize_text(starter[path])
        for path, content in files.items()
    )


def _cleanup_workspace(ws: object) -> None:
    cleanup = getattr(ws, "cleanup", None)
    if callable(cleanup):
        cleanup()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _conn_get(conn: sqlite3.Connection, model: type[M], table: str, key: str, value: str) -> M | None:
    """Read one record on the caller's transaction connection (never opens a second connection)."""
    row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (value,)).fetchone()  # noqa: S608 fixed identifiers
    return _record(model, row) if row is not None else None


def validate_agent_client(agent_client: str | None) -> str | None:
    """Parse the external agent's self-reported client slug (e.g. 'claude-code')."""
    if agent_client is None:
        return None
    if not isinstance(agent_client, str) or not AGENT_CLIENT_PATTERN.fullmatch(agent_client):
        raise ValidationError(
            "agent_client must be a short lowercase slug (letters, digits, '.', '_', '-'; max 40)."
        )
    return agent_client


def _require_agent_client(agent_client: str | None) -> str:
    validated = validate_agent_client(agent_client)
    if validated is None:
        raise ValidationError("agent_client is required.")
    return validated


def _validate_slug(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value):
        raise ValidationError(
            f"{field} must be a lowercase slug (letters, digits, '.', '_', '-'; max 80)."
        )
    return value


def _agent_tag(agent_client: str | None) -> dict[str, str]:
    return {"agent_client": agent_client} if agent_client else {}


def _bounded_text(value: str, *, field: str, limit: int, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string.")
    text = value.strip()
    if required and not text:
        raise ValidationError(f"{field} is required.")
    if len(text) > limit:
        raise ValidationError(f"{field} exceeds {limit} characters.")
    return text


def _validate_files_map(files: Mapping[str, str], *, field: str, require_relative: bool = True) -> dict[str, str]:
    if not isinstance(files, Mapping):
        raise ValidationError(f"{field} must be a mapping of path to text.")
    if len(files) > MAX_SUBMISSION_FILES:
        raise ValidationError(f"{field} exceeds maximum file count ({MAX_SUBMISSION_FILES}).")
    normalized: dict[str, str] = {}
    total_bytes = 0
    for raw_key, content in files.items():
        if not isinstance(raw_key, str) or not raw_key or len(raw_key) > MAX_SUBMISSION_KEY_CHARS:
            raise ValidationError(
                f"{field} key must be a non-empty string up to {MAX_SUBMISSION_KEY_CHARS} characters."
            )
        if not isinstance(content, str):
            raise ValidationError(f"{field}['{raw_key}'] must be text.")
        key = str(validate_relative_path(raw_key)) if require_relative else raw_key
        total_bytes += len(content.encode("utf-8"))
        if total_bytes > MAX_SUBMISSION_BYTES:
            raise ValidationError(f"{field} exceeds maximum total size ({MAX_SUBMISSION_BYTES} bytes).")
        normalized[key] = content
    return normalized


def _deep_merge(base: dict[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _public_exercise_dict(ex: models.ExerciseVersion) -> dict[str, Any]:
    data = ex.model_dump(
        mode="json",
        exclude={"solution_ref", "negative_solution_ref", "protected_tests", "reference_solution", "hints"},
    )
    template = resolve_trusted_template(ex)
    data["file_allowlist"] = list(ex.file_allowlist) if ex.file_allowlist else (
        ["response.md"] if template == "manual" else []
    )
    data["starter_files"] = dict(ex.starter_files)
    data["public_tests"] = list(ex.public_tests)
    data["protected_tests_count"] = len(ex.protected_tests)
    data["available_hint_levels"] = sorted(ex.hints.keys())
    data["is_executable"] = template != "manual"
    return data


def _normalize_deleted_events(events: list[models.LearningEvent]) -> list[models.LearningEvent]:
    normalized: list[models.LearningEvent] = []
    for ev in events:
        if (
            ev.event_type == EventType.DATA_DELETED.value
            and "scope" not in ev.payload
            and not ev.payload.get("delete_all")
        ):
            pid = ev.payload.get("project_id")
            sid = ev.payload.get("skill_id")
            if pid and sid:
                scope = "project_skill"
            elif pid:
                scope = "project"
            elif sid:
                scope = "skill"
            else:
                scope = "learner"
            normalized.append(ev.model_copy(update={"payload": {**ev.payload, "scope": scope}}))
        else:
            normalized.append(ev)
    return normalized


class ForgeService:
    """Single-process modular-monolith application service for FORGE v1."""

    def __init__(
        self,
        forge_home: Path | str | None = None,
        *,
        repo_root: Path | str | None = None,
        config: ForgeConfig | None = None,
    ) -> None:
        self.forge_home = (
            Path(forge_home).expanduser().resolve() if forge_home is not None else get_forge_home()
        )
        self.forge_home.mkdir(parents=True, exist_ok=True)
        self.repo_root = (
            Path(repo_root).expanduser().resolve() if repo_root is not None else resolve_repo_root()
        )
        self.config = config if config is not None else load_config(forge_home=self.forge_home)

        self.db = Database(self.forge_home / "forge.db")
        self.db.migrate()
        self.store = EvidenceStore(self.db)
        self.repo = ForgeRepository(self.db)
        self.source_index = SourceIndex(self.db)

        self.scheduler = Scheduler(self.config)
        self.postgres_runner = PostgresRLSRunner()
        self.controller = TrustedTestController(
            fixtures_dir=self.repo_root / "content" / "fixtures",
            postgres_runner=self.postgres_runner,
        )

        self._runs_lock = threading.Lock()
        self._active_cancel_events: dict[str, threading.Event] = {}
        self._isolation_ready_cache: bool | None = None

    @property
    def curriculum(self) -> CurriculumGraph:
        """Build the current curriculum DAG directly from persisted SQLite records."""
        return self._load_curriculum_graph(latest_exercises_only=True)

    def _load_curriculum_graph(self, *, latest_exercises_only: bool = True) -> CurriculumGraph:
        skills = self.repo.list(models.Skill)
        skill_versions = self.repo.list(models.SkillVersion)
        prerequisites = self.repo.list(models.SkillPrerequisite)
        exercises = self.repo.list(models.ExerciseVersion)
        sources = [s for s in self.repo.list(models.Source) if s.source_kind != "repo_snapshot"]
        return build_curriculum_graph(
            skills,
            skill_versions,
            exercises,
            prerequisites=prerequisites,
            sources=sources,
            latest_exercises_only=latest_exercises_only,
        )

    def get_isolation_ready(self, *, refresh: bool = False) -> bool:
        """Return cached isolated container availability without slowing health polls."""
        if self._isolation_ready_cache is None or refresh:
            iso = check_isolation(self.config.runner)
            self._isolation_ready_cache = bool(iso.available and all(iso.images_ready.values()))
        return self._isolation_ready_cache

    def _build_replay_reducer(self) -> ReplayReducer:
        all_exercises = {ex.exercise_version_id: ex for ex in self.repo.list(models.ExerciseVersion)}
        skills = {s.skill_id: s for s in self.repo.list(models.Skill)}
        cfg = self.config

        def _reducer(events: list[models.LearningEvent]) -> tuple[list[models.MasteryView], list[models.Review]]:
            return replay_learning_state(
                _normalize_deleted_events(events),
                config=cfg,
                exercises_by_id=all_exercises,
                skills_by_id=skills,
            )

        return _reducer

    def _replay_learner(self, learner_id: str) -> dict[str, int]:
        return self.store.replay(self._build_replay_reducer(), learner_id=learner_id)

    def get_active_learner(self) -> models.Learner | None:
        learners = self.repo.list(models.Learner)
        return learners[0] if learners else None

    def ensure_learner(self) -> models.Learner:
        existing = self.get_active_learner()
        if existing is not None:
            return existing
        learner = models.Learner(
            learner_id=DEFAULT_LEARNER_ID,
            locale=self.config.learner.locale,
            explanation_locale=self.config.learner.explanation_locale,
            timezone=self.config.learner.timezone,
            goals=list(self.config.learner.goals),
            preferences={"daily_minutes": self.config.learner.daily_minutes},
            created_at=_now_iso(),
        )
        self.repo.upsert(learner)
        return learner

    def _resolve_exercise(self, exercise_version_id: str) -> models.ExerciseVersion:
        stored = self.repo.get(models.ExerciseVersion, exercise_version_id)
        if stored is None:
            raise NotFoundError(f"Unknown exercise version '{exercise_version_id}'.")
        return stored

    def _read_solution_text(self, exercise: models.ExerciseVersion) -> str | None:
        if exercise.reference_solution:
            if len(exercise.reference_solution) == 1:
                return next(iter(exercise.reference_solution.values()))
            parts = [
                f"# {path}\n{content}"
                for path, content in sorted(exercise.reference_solution.items())
            ]
            return "\n\n".join(parts)
        return None

    # ------------------------------------------------------------------
    # Workspace & Diagnostics
    # ------------------------------------------------------------------

    def init_workspace(self) -> dict[str, Any]:
        cfg_path = default_config_path(self.forge_home)
        if not cfg_path.exists():
            save_config(self.config, cfg_path)
        self.db.migrate()
        learner = self.ensure_learner()
        curriculum = self.curriculum
        return {
            "forge_home": str(self.forge_home),
            "config_path": str(cfg_path),
            "db_path": str(self.db.db_path),
            "learner": learner.model_dump(mode="json"),
            "skills_count": len(curriculum.skills),
            "exercises_count": len(curriculum.exercises),
            "sources_count": len(curriculum.sources),
        }

    def doctor(self) -> dict[str, Any]:
        import os
        import sys

        fts5_ok = False
        try:
            with self.db.connection() as conn:
                conn.execute("SELECT count(*) FROM source_chunks_fts").fetchone()
                fts5_ok = True
        except sqlite3.Error:
            fts5_ok = False

        writable = os.access(self.forge_home, os.W_OK)
        isolation = check_isolation(self.config.runner)
        self._isolation_ready_cache = bool(isolation.available and all(isolation.images_ready.values()))

        toolchains = {
            "git": shutil.which("git") is not None,
            "docker": shutil.which("docker") is not None,
            "rustc": shutil.which("rustc") is not None,
            "node": shutil.which("node") is not None,
            "pnpm": shutil.which("pnpm") is not None,
            "pypdfium2": importlib.util.find_spec("pypdfium2") is not None,
        }

        unavailable: list[str] = []
        remediation: list[str] = []
        if not fts5_ok:
            unavailable.append("sqlite_fts5")
            remediation.append("Ensure SQLite is compiled with FTS5 and run 'forge init'.")
        if not isolation.available:
            unavailable.append("isolated_runner")
            if isolation.remediation:
                remediation.append(isolation.remediation)
        else:
            missing_imgs = [img for img, ready in isolation.images_ready.items() if not ready]
            if missing_imgs:
                unavailable.append(f"runner_images:{','.join(missing_imgs)}")
                remediation.append(
                    "Build or pull missing runner images: python scripts/setup_runners.py (and docker pull postgres:16)."
                )

        overall_ok = fts5_ok and writable and isolation.available and all(isolation.images_ready.values())
        return {
            "status": "ok" if overall_ok else "degraded",
            "python": {
                "version": platform.python_version(),
                "executable": sys.executable,
                "ok": True,
            },
            "sqlite": {
                "version": sqlite3.sqlite_version,
                "fts5": fts5_ok,
                "db_path": str(self.db.db_path),
                "ok": fts5_ok,
            },
            "data_dir": {
                "path": str(self.forge_home),
                "exists": self.forge_home.exists(),
                "writable": writable,
                "config_exists": default_config_path(self.forge_home).exists(),
            },
            "runner_isolation": isolation.model_dump(mode="json"),
            "toolchains": toolchains,
            "unavailable_capabilities": unavailable,
            "remediation": remediation,
        }

    # ------------------------------------------------------------------
    # Daily Mission & Skills
    # ------------------------------------------------------------------

    def get_mission(
        self,
        minutes: int = 60,
        project_id: str | None = None,
        override_blocked: bool = False,
    ) -> dict[str, Any]:
        learner = self.get_active_learner()
        now_utc = datetime.now(UTC)
        tz = learner.timezone if learner else self.config.learner.timezone
        today_local = now_utc.astimezone(_zone(tz)).date()

        mastery_views = (
            {m.skill_id: m for m in self.repo.list(models.MasteryView) if m.learner_id == learner.learner_id}
            if learner
            else {}
        )
        reviews = (
            {r.skill_id: r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id}
            if learner
            else {}
        )

        projects = self.repo.list(models.Project)
        current_project: models.Project | None = None
        if project_id is not None:
            current_project = self.repo.get(models.Project, project_id)
            if current_project is None:
                raise NotFoundError(f"Unknown project '{project_id}'.")
        elif projects:
            current_project = projects[0]

        project_skill_rows: list[models.ProjectSkill] = []
        project_weights: dict[str, float] = {}
        decisions_count = 0
        if current_project is not None:
            if current_project.latest_snapshot_id:
                project_skill_rows = [
                    ps
                    for ps in self.repo.list(models.ProjectSkill)
                    if ps.snapshot_id == current_project.latest_snapshot_id
                    and ps.approval_status != "rejected"
                ]
                for ps in project_skill_rows:
                    weight = ps.relevance if ps.approval_status == "approved" else ps.relevance * 0.5
                    project_weights[ps.skill_id] = max(project_weights.get(ps.skill_id, 0.0), weight)
            decisions_count = sum(
                1 for d in self.repo.list(models.Decision) if d.project_id == current_project.project_id
            )

        all_attempts = (
            [a for a in self.repo.list(models.Attempt) if a.learner_id == learner.learner_id]
            if learner
            else []
        )
        all_grades = {g.attempt_id: g for g in self.repo.list(models.Grade)}
        all_runs_by_attempt: dict[str, list[models.Run]] = {}
        for run in self.repo.list(models.Run):
            all_runs_by_attempt.setdefault(run.attempt_id, []).append(run)

        misconceptions: dict[str, float] = {}
        for att in all_attempts:
            grade = all_grades.get(att.attempt_id)
            if grade is not None and grade.result == "fail":
                misconceptions[att.skill_id] = 1.0

        curriculum = self.curriculum
        plan = self.scheduler.plan(
            curriculum.skills,
            mastery_views,
            reviews,
            _schedulable_exercises(curriculum.exercises),
            project_skills=project_weights,
            misconceptions=misconceptions,
            skill_versions=curriculum.skill_versions,
            budget_minutes=minutes,
            now_utc=now_utc,
            timezone=tz,
            allow_override_blocked=override_blocked,
        )

        enriched_tasks: list[dict[str, Any]] = []
        for task in plan.tasks:
            skill = curriculum.skills.get(task.skill_id)
            ex = curriculum.exercises.get(task.exercise_version_id)
            enriched_tasks.append(
                {
                    **task.model_dump(mode="json"),
                    "skill_title": skill.title if skill else task.skill_id,
                    "track": skill.track if skill else "",
                    "exercise_kind": ex.kind.value if ex else "",
                    "runner": ex.runner if ex else "manual",
                    "verification_kind": ex.verification_kind.value if ex else "rubric_only",
                    "simulation_label": ex.simulation_label if ex else None,
                    "reason": "; ".join(task.top_factors),
                }
            )

        due_reviews: list[dict[str, Any]] = []
        for sid, rev in sorted(reviews.items()):
            if rev.state != ReviewState.COMPLETED and review_date(rev, tz) <= today_local:
                skill = curriculum.skills.get(sid)
                overdue_days = (today_local - review_date(rev, tz)).days
                due_reviews.append(
                    {
                        **rev.model_dump(mode="json"),
                        "skill_title": skill.title if skill else sid,
                        "overdue_days": overdue_days,
                    }
                )
        due_reviews.sort(key=lambda item: (-item["overdue_days"], item["skill_id"]))

        recent_independent: list[dict[str, Any]] = []
        for att in sorted(all_attempts, key=lambda a: (a.submitted_at or a.updated_at), reverse=True):
            grade = all_grades.get(att.attempt_id)
            if (
                not att.is_assisted
                and not att.solution_revealed
                and att.highest_hint_level == HintLevel.H0
                and att.mode in (AssistanceMode.PRACTICE, AssistanceMode.INDEPENDENT)
                and att.self_attestation in (SelfAttestation.INDEPENDENT, SelfAttestation.DOCS_ONLY)
                and grade is not None
                and grade.result == "pass"
                and grade.correct is True
            ):
                runs = all_runs_by_attempt.get(att.attempt_id, [])
                latest_run = runs[-1] if runs else None
                ex_obj = self._resolve_exercise(att.exercise_version_id)
                recent_independent.append(
                    {
                        "attempt_id": att.attempt_id,
                        "skill_id": att.skill_id,
                        "exercise_version_id": att.exercise_version_id,
                        "submitted_at": att.submitted_at or att.updated_at,
                        "verification_kind": (
                            latest_run.verification_kind.value
                            if latest_run
                            else ex_obj.verification_kind.value
                        ),
                        "simulation_label": latest_run.simulation_label if latest_run else None,
                        "test_author": (latest_run.test_author if latest_run else None) or ex_obj.author,
                    }
                )
            if len(recent_independent) >= 10:
                break

        demonstrated_count = 0
        practicing_count = 0
        review_due_count = 0
        assessed_count = 0
        skills_needing_practice: list[dict[str, Any]] = []
        for sid in curriculum.topological_order:
            skill = curriculum.skills[sid]
            view = mastery_views.get(sid)
            rev = reviews.get(sid)
            observed = view is not None and bool(view.evidence_ids)
            label = effective_display_label(view, rev, today_local, timezone=tz)
            if observed:
                assessed_count += 1
            if label == MasteryLabel.INDEPENDENTLY_DEMONSTRATED:
                demonstrated_count += 1
            elif label == MasteryLabel.REVIEW_DUE:
                review_due_count += 1
            elif label == MasteryLabel.PRACTICING:
                practicing_count += 1

            if label != MasteryLabel.INDEPENDENTLY_DEMONSTRATED:
                skills_needing_practice.append(
                    {
                        "skill_id": sid,
                        "title": skill.title,
                        "track": skill.track,
                        "display_label": label.value,
                        "p": view.p if observed else None,
                        "project_relevant": sid in project_weights,
                    }
                )

        skills_needing_practice.sort(
            key=lambda item: (
                item["display_label"] != MasteryLabel.REVIEW_DUE.value,
                not item["project_relevant"],
                item["p"] if item["p"] is not None else self.config.learning.bkt.initial,
                item["skill_id"],
            )
        )

        approved_ps = [ps for ps in project_skill_rows if ps.approval_status == "approved"]
        completed_project_skills = sum(
            1
            for ps in approved_ps
            if mastery_views.get(ps.skill_id) is not None
            and mastery_views[ps.skill_id].policy_state == MasteryLabel.INDEPENDENTLY_DEMONSTRATED
        )
        total_skills = len(curriculum.skills)

        active_sessions = (
            [
                s.model_dump(mode="json")
                for s in self.repo.list(models.Session)
                if s.learner_id == learner.learner_id and s.state == SessionState.ACTIVE
            ]
            if learner
            else []
        )
        active_attempts = (
            [
                a.model_dump(mode="json")
                for a in all_attempts
                if a.state in (AttemptState.ACTIVE, AttemptState.EVALUATION_FAILED)
            ]
            if learner
            else []
        )

        return {
            "available_minutes": minutes,
            "timezone": tz,
            "today_local": today_local.isoformat(),
            "current_project": current_project.model_dump(mode="json") if current_project else None,
            "recommended_next": enriched_tasks[0] if enriched_tasks else None,
            "plan": {
                "tasks": enriched_tasks,
                "total_minutes": plan.total_minutes,
                "note": plan.note,
            },
            "due_reviews": due_reviews,
            "recent_independent_evidence": recent_independent,
            "skills_needing_practice": skills_needing_practice[:12],
            "learning_objectives": [
                obj.model_dump(mode="json") for obj in (learner.learning_objectives if learner else [])
            ],
            "project_completion": {
                "project_id": current_project.project_id if current_project else None,
                "mapped_skills": len(project_skill_rows),
                "approved_skills": len(approved_ps),
                "demonstrated_mapped_skills": completed_project_skills,
                "decisions_recorded": decisions_count,
                "fraction": round(completed_project_skills / len(approved_ps), 4) if approved_ps else None,
            },
            "learning_progress": {
                "total_skills": total_skills,
                "assessed_skills": assessed_count,
                "unassessed_skills": total_skills - assessed_count,
                "practicing_skills": practicing_count,
                "review_due_skills": review_due_count,
                "demonstrated_skills": demonstrated_count,
                "fraction": round(demonstrated_count / total_skills, 4) if total_skills else None,
            },
            "active_sessions": active_sessions,
            "active_attempts": active_attempts,
            "calibration_disclaimer": CALIBRATION_DISCLAIMER,
        }

    def list_skills(self, track: str | None = None, q: str | None = None) -> dict[str, Any]:
        curriculum = self.curriculum
        learner = self.get_active_learner()
        tz = learner.timezone if learner else self.config.learner.timezone
        today_local = datetime.now(UTC).astimezone(_zone(tz)).date()

        mastery_views = (
            {m.skill_id: m for m in self.repo.list(models.MasteryView) if m.learner_id == learner.learner_id}
            if learner
            else {}
        )
        reviews = (
            {r.skill_id: r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id}
            if learner
            else {}
        )

        track_norm = track.strip().lower() if track else None
        q_norm = q.strip().lower() if q else None
        tracks: set[str] = set()
        items: list[dict[str, Any]] = []
        edges: list[dict[str, str]] = []

        for sid in curriculum.topological_order:
            skill = curriculum.skills[sid]
            tracks.add(skill.track)
            for prereq in skill.prerequisite_ids:
                edges.append({"from": prereq, "to": sid})

            if track_norm and skill.track.lower() != track_norm:
                continue
            if q_norm:
                haystack = f"{skill.skill_id} {skill.title} {skill.description} {skill.track}".lower()
                if q_norm not in haystack:
                    continue

            view = mastery_views.get(sid)
            rev = reviews.get(sid)
            label = effective_display_label(view, rev, today_local, timezone=tz)
            observed = view is not None and bool(view.evidence_ids)
            items.append(
                {
                    "skill_id": skill.skill_id,
                    "pack_id": skill.pack_id,
                    "title": skill.title,
                    "description": skill.description,
                    "track": skill.track,
                    "difficulty": skill.difficulty,
                    "origin": skill.origin.value,
                    "author": skill.author,
                    "current_version": skill.current_version,
                    "is_practical": skill.is_practical,
                    "prerequisite_ids": list(skill.prerequisite_ids),
                    "display_label": label.value,
                    "policy_state": view.policy_state.value if observed else MasteryLabel.UNASSESSED.value,
                    "p": view.p if observed else None,
                    "evidence_count": len(view.evidence_ids) if observed else 0,
                    "next_review_date": rev.due_local_date if rev else None,
                    "review_state": rev.state.value if rev else None,
                }
            )

        return {
            "skills": items,
            "tracks": sorted(tracks),
            "edges": edges,
            "calibration_disclaimer": CALIBRATION_DISCLAIMER,
        }

    def get_skill_detail(self, skill_id: str) -> dict[str, Any]:
        curriculum = self.curriculum
        skill = curriculum.skills.get(skill_id)
        if skill is None:
            raise NotFoundError(f"Unknown skill '{skill_id}'.")
        sv = curriculum.skill_versions[f"{skill_id}@{skill.current_version}"]

        learner = self.get_active_learner()
        tz = learner.timezone if learner else self.config.learner.timezone
        today_local = datetime.now(UTC).astimezone(_zone(tz)).date()

        mastery_views = (
            {m.skill_id: m for m in self.repo.list(models.MasteryView) if m.learner_id == learner.learner_id}
            if learner
            else {}
        )
        reviews = (
            {r.skill_id: r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id}
            if learner
            else {}
        )
        view = mastery_views.get(skill_id)
        rev = reviews.get(skill_id)
        display_label = effective_display_label(view, rev, today_local, timezone=tz)
        observed = view is not None and bool(view.evidence_ids)

        prereq_gaps: list[dict[str, Any]] = []
        for prereq_id in skill.prerequisite_ids:
            p_skill = curriculum.skills.get(prereq_id)
            p_view = mastery_views.get(prereq_id)
            p_rev = reviews.get(prereq_id)
            p_label = effective_display_label(p_view, p_rev, today_local, timezone=tz)
            if p_view is None or p_view.policy_state != MasteryLabel.INDEPENDENTLY_DEMONSTRATED:
                prereq_gaps.append(
                    {
                        "skill_id": prereq_id,
                        "title": p_skill.title if p_skill else prereq_id,
                        "display_label": p_label.value,
                    }
                )

        dependents = [
            s.skill_id for s in curriculum.skills.values() if skill_id in s.prerequisite_ids
        ]
        dag_edges = [
            *[{"from": pid, "to": skill_id} for pid in skill.prerequisite_ids],
            *[{"from": skill_id, "to": dep_id} for dep_id in sorted(dependents)],
        ]

        projects_by_id = {p.project_id: p for p in self.repo.list(models.Project)}
        snapshots_by_id = {s.snapshot_id: s for s in self.repo.list(models.Snapshot)}
        linked_locations: list[dict[str, Any]] = []
        for ps in self.repo.list(models.ProjectSkill):
            if ps.skill_id != skill_id:
                continue
            snap = snapshots_by_id.get(ps.snapshot_id)
            proj = projects_by_id.get(snap.project_id) if snap else None
            if proj and proj.latest_snapshot_id != ps.snapshot_id:
                continue
            linked_locations.append(
                {
                    "project_skill_id": ps.project_skill_id,
                    "project_id": proj.project_id if proj else None,
                    "project_alias": proj.root_alias if proj else None,
                    "snapshot_id": ps.snapshot_id,
                    "approval_status": ps.approval_status,
                    "relevance": ps.relevance,
                    "hypothesis": ps.hypothesis,
                    "source_spans": ps.source_spans,
                }
            )

        skill_attempts = (
            [
                a
                for a in self.repo.list(models.Attempt)
                if a.learner_id == learner.learner_id and a.skill_id == skill_id
            ]
            if learner
            else []
        )
        attempt_ids = {a.attempt_id for a in skill_attempts}
        runs_by_attempt = {}
        for r in self.repo.list(models.Run):
            if r.attempt_id in attempt_ids:
                runs_by_attempt.setdefault(r.attempt_id, []).append(r)

        evidence_types: dict[str, int] = {}
        for att in skill_attempts:
            runs = runs_by_attempt.get(att.attempt_id, [])
            if runs:
                vk = runs[-1].verification_kind.value
            else:
                vk = self._resolve_exercise(att.exercise_version_id).verification_kind.value
            evidence_types[vk] = evidence_types.get(vk, 0) + 1

        bkt_events = (
            [
                ev.model_dump(mode="json")
                for ev in self.store.list_events(learner.learner_id)
                if ev.payload.get("skill_id") == skill_id or ev.payload.get("attempt_id") in attempt_ids
            ]
            if learner
            else []
        )

        exercises = [
            _public_exercise_dict(ex)
            for ex in curriculum.exercises.values()
            if ex.skill_id == skill_id
        ]
        sources = [
            curriculum.sources[origin].model_dump(mode="json", exclude={"content"})
            for origin in sv.sources
            if origin in curriculum.sources
        ]

        return {
            "skill": skill.model_dump(mode="json"),
            "skill_version": sv.model_dump(mode="json"),
            "display_label": display_label.value,
            "policy_state": view.policy_state.value if observed else MasteryLabel.UNASSESSED.value,
            "p": view.p if observed else None,
            "p_before_last": view.p_before_last if observed else None,
            "last_explanation": view.last_explanation if observed else "Unassessed: no eligible independent evidence yet.",
            "calibration_disclaimer": CALIBRATION_DISCLAIMER,
            "evidence_count": len(view.evidence_ids) if observed else 0,
            "evidence_types": evidence_types,
            "independent_pass_count": view.independent_pass_count if observed else 0,
            "distinct_passed_exercises": list(view.distinct_passed_exercises) if observed else [],
            "practical_verified": view.practical_verified if observed else False,
            "next_review_date": rev.due_local_date if rev else None,
            "review_state": rev.state.value if rev else None,
            "review_timezone": rev.timezone if rev else tz,
            "prereq_gaps": prereq_gaps,
            "dependents": sorted(dependents),
            "dag_edges": dag_edges,
            "linked_project_locations": linked_locations,
            "bkt_events": bkt_events,
            "exercises": exercises,
            "sources": sources,
        }

    # ------------------------------------------------------------------
    # Agent-Authored Curriculum & Content Migration
    # ------------------------------------------------------------------

    def upsert_skill(
        self,
        *,
        agent_client: str,
        skill_id: str,
        title: str,
        description: str,
        track: str,
        difficulty: int = 2,
        is_practical: bool = True,
        objectives: list[str | ObjectiveKind] | None = None,
        sources: list[str] | None = None,
        misconceptions: list[Mapping[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Create a new skill or bump its version on change without rewriting history."""
        agent_client = _require_agent_client(agent_client)
        skill_id = _validate_slug(skill_id, field="skill_id")
        clean_title = _bounded_text(title, field="title", limit=MAX_SKILL_TITLE_CHARS, required=True)
        clean_desc = _bounded_text(description, field="description", limit=MAX_SKILL_DESC_CHARS, required=True)
        clean_track = _bounded_text(track, field="track", limit=MAX_TRACK_CHARS, required=True)
        if not isinstance(difficulty, int) or isinstance(difficulty, bool) or not 1 <= difficulty <= 5:
            raise ValidationError("difficulty must be an integer between 1 and 5.")

        if objectives is None:
            parsed_objectives = (
                [
                    ObjectiveKind.CONCEPTUAL,
                    ObjectiveKind.IMPLEMENTATION,
                    ObjectiveKind.DEBUGGING,
                    ObjectiveKind.TRANSFER,
                ]
                if is_practical
                else [ObjectiveKind.CONCEPTUAL, ObjectiveKind.TRANSFER]
            )
        else:
            parsed_objectives = []
            for obj in objectives:
                try:
                    kind = obj if isinstance(obj, ObjectiveKind) else ObjectiveKind(obj)
                except ValueError as exc:
                    raise ValidationError(f"Unknown objective kind '{obj}'.") from exc
                if kind not in parsed_objectives:
                    parsed_objectives.append(kind)
            if not parsed_objectives:
                raise ValidationError("objectives must contain at least one valid objective kind.")

        raw_sources = list(sources or [])
        if len(raw_sources) > MAX_SOURCES_PER_SKILL:
            raise ValidationError(f"At most {MAX_SOURCES_PER_SKILL} sources are accepted per skill.")
        clean_sources = [_bounded_text(s, field="source", limit=500, required=True) for s in raw_sources]

        raw_misconceptions = list(misconceptions or [])
        if len(raw_misconceptions) > MAX_MISCONCEPTIONS_PER_SKILL:
            raise ValidationError(f"At most {MAX_MISCONCEPTIONS_PER_SKILL} misconceptions are accepted per skill.")
        clean_misconceptions: list[dict[str, str]] = []
        for item in raw_misconceptions:
            if not isinstance(item, Mapping):
                raise ValidationError("Each misconception must be a mapping of string keys to strings.")
            clean_misconceptions.append(
                {
                    _bounded_text(str(k), field="misconception key", limit=60, required=True): _bounded_text(
                        str(v), field="misconception value", limit=1000
                    )
                    for k, v in item.items()
                }
            )

        learner = self.ensure_learner()
        now_iso = _now_iso()
        existing = self.repo.get(models.Skill, skill_id)

        if existing is not None:
            prereqs = sorted(
                e.prerequisite_id
                for e in self.repo.list(models.SkillPrerequisite)
                if e.skill_id == skill_id
            )
            current_sv = self.repo.get(models.SkillVersion, f"{skill_id}@{existing.current_version}")
            content_hash = compute_content_hash(
                {
                    "skill_id": skill_id,
                    "title": clean_title,
                    "description": clean_desc,
                    "track": clean_track,
                    "difficulty": difficulty,
                    "is_practical": bool(is_practical),
                    "objectives": [o.value for o in parsed_objectives],
                    "prerequisite_ids": prereqs,
                    "sources": clean_sources,
                    "misconceptions": clean_misconceptions,
                }
            )
            unchanged = (
                current_sv is not None
                and existing.title == clean_title
                and existing.description == clean_desc
                and existing.track == clean_track
                and existing.difficulty == difficulty
                and existing.is_practical == bool(is_practical)
                and current_sv.objectives == parsed_objectives
                and current_sv.sources == clean_sources
                and current_sv.misconceptions == clean_misconceptions
            )
            if unchanged:
                assert current_sv is not None
                return {
                    "skill": existing.model_dump(mode="json"),
                    "skill_version": current_sv.model_dump(mode="json"),
                    "created": False,
                    "version_bumped": False,
                }

            next_version = existing.current_version + 1
            updated_skill = existing.model_copy(
                update={
                    "title": clean_title,
                    "description": clean_desc,
                    "track": clean_track,
                    "difficulty": difficulty,
                    "is_practical": bool(is_practical),
                    "current_version": next_version,
                    "author": agent_client,
                    "updated_at": now_iso,
                }
            )
            new_sv = models.SkillVersion(
                skill_version_id=f"{skill_id}@{next_version}",
                skill_id=skill_id,
                version=next_version,
                objectives=parsed_objectives,
                prerequisite_ids=prereqs,
                sources=clean_sources,
                misconceptions=clean_misconceptions,
                content_hash=content_hash,
            )
            with self.db.transaction() as conn:
                _upsert(conn, updated_skill)
                _upsert(conn, new_sv)
            self.store.append(
                DomainEvent(
                    event_type=EventType.SKILL_AUTHORED,
                    learner_id=learner.learner_id,
                    payload={
                        "skill_id": skill_id,
                        "version": next_version,
                        "action": "updated",
                        "title": clean_title,
                        "track": clean_track,
                        **_agent_tag(agent_client),
                    },
                    occurred_at=now_iso,
                    idempotency_key=f"skill-authored:{skill_id}@{next_version}",
                )
            )
            return {
                "skill": updated_skill.model_dump(mode="json"),
                "skill_version": new_sv.model_dump(mode="json"),
                "created": False,
                "version_bumped": True,
            }

        content_hash = compute_content_hash(
            {
                "skill_id": skill_id,
                "title": clean_title,
                "description": clean_desc,
                "track": clean_track,
                "difficulty": difficulty,
                "is_practical": bool(is_practical),
                "objectives": [o.value for o in parsed_objectives],
                "prerequisite_ids": [],
                "sources": clean_sources,
                "misconceptions": clean_misconceptions,
            }
        )
        new_skill = models.Skill(
            skill_id=skill_id,
            pack_id="",
            title=clean_title,
            description=clean_desc,
            track=clean_track,
            current_version=1,
            is_practical=bool(is_practical),
            difficulty=difficulty,
            origin=ContentOrigin.AGENT,
            author=agent_client,
            created_at=now_iso,
            updated_at=now_iso,
        )
        new_sv = models.SkillVersion(
            skill_version_id=f"{skill_id}@1",
            skill_id=skill_id,
            version=1,
            objectives=parsed_objectives,
            prerequisite_ids=[],
            sources=clean_sources,
            misconceptions=clean_misconceptions,
            content_hash=content_hash,
        )
        with self.db.transaction() as conn:
            _upsert(conn, new_skill)
            _upsert(conn, new_sv)
        self.store.append(
            DomainEvent(
                event_type=EventType.SKILL_AUTHORED,
                learner_id=learner.learner_id,
                payload={
                    "skill_id": skill_id,
                    "version": 1,
                    "action": "created",
                    "title": clean_title,
                    "track": clean_track,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"skill-authored:{skill_id}@1",
            )
        )
        return {
            "skill": new_skill.model_dump(mode="json"),
            "skill_version": new_sv.model_dump(mode="json"),
            "created": True,
            "version_bumped": True,
        }

    def add_prerequisite(
        self,
        *,
        agent_client: str,
        skill_id: str,
        prerequisite_id: str,
    ) -> dict[str, Any]:
        """Add a directed prerequisite edge (prerequisite_id -> skill_id), rejecting cycles/self/unknowns."""
        agent_client = _require_agent_client(agent_client)
        learner = self.ensure_learner()
        with self.db.transaction() as conn:
            skill = _conn_get(conn, models.Skill, "skills", "skill_id", skill_id)
            if skill is None:
                raise NotFoundError(f"Unknown skill '{skill_id}'.")
            if _conn_get(conn, models.Skill, "skills", "skill_id", prerequisite_id) is None:
                raise NotFoundError(f"Unknown prerequisite skill '{prerequisite_id}'.")

            existing_edges = [
                (r["skill_id"], r["prerequisite_id"])
                for r in conn.execute("SELECT skill_id, prerequisite_id FROM skill_prerequisites")
            ]
            if (skill_id, prerequisite_id) in existing_edges:
                current_prereqs = sorted(p for s, p in existing_edges if s == skill_id)
                return {
                    "skill_id": skill_id,
                    "prerequisite_id": prerequisite_id,
                    "added": False,
                    "skill_version": skill.current_version,
                    "prerequisite_ids": current_prereqs,
                }

            all_skill_ids = {r["skill_id"] for r in conn.execute("SELECT skill_id FROM skills")}
            validate_prerequisite_edge(all_skill_ids, existing_edges, skill_id, prerequisite_id)

            now_iso = _now_iso()
            current_sv = _conn_get(
                conn, models.SkillVersion, "skill_versions", "skill_version_id", f"{skill_id}@{skill.current_version}"
            )
            updated_prereqs = sorted({*(p for s, p in existing_edges if s == skill_id), prerequisite_id})
            next_version = skill.current_version + 1
            updated_skill = skill.model_copy(
                update={"current_version": next_version, "author": agent_client, "updated_at": now_iso}
            )
            new_sv = models.SkillVersion(
                skill_version_id=f"{skill_id}@{next_version}",
                skill_id=skill_id,
                version=next_version,
                objectives=current_sv.objectives if current_sv else [ObjectiveKind.CONCEPTUAL],
                prerequisite_ids=updated_prereqs,
                sources=current_sv.sources if current_sv else [],
                misconceptions=current_sv.misconceptions if current_sv else [],
                content_hash=compute_content_hash(
                    {
                        "skill_id": skill_id,
                        "version": next_version,
                        "prerequisite_ids": updated_prereqs,
                    }
                ),
            )
            edge_row = models.SkillPrerequisite(
                skill_id=skill_id,
                prerequisite_id=prerequisite_id,
                author=agent_client,
                created_at=now_iso,
            )
            _upsert(conn, edge_row)
            _upsert(conn, updated_skill)
            _upsert(conn, new_sv)

        self.store.append(
            DomainEvent(
                event_type=EventType.PREREQUISITE_UPDATED,
                learner_id=learner.learner_id,
                payload={
                    "skill_id": skill_id,
                    "prerequisite_id": prerequisite_id,
                    "action": "added",
                    "skill_version": next_version,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"prereq-add:{skill_id}:{prerequisite_id}:{next_version}",
            )
        )
        return {
            "skill_id": skill_id,
            "prerequisite_id": prerequisite_id,
            "added": True,
            "skill_version": next_version,
            "prerequisite_ids": updated_prereqs,
        }

    def remove_prerequisite(
        self,
        *,
        agent_client: str,
        skill_id: str,
        prerequisite_id: str,
    ) -> dict[str, Any]:
        """Remove a directed prerequisite edge cleanly and bump the skill version."""
        agent_client = _require_agent_client(agent_client)
        learner = self.ensure_learner()
        now_iso = _now_iso()
        with self.db.transaction() as conn:
            skill = _conn_get(conn, models.Skill, "skills", "skill_id", skill_id)
            if skill is None:
                raise NotFoundError(f"Unknown skill '{skill_id}'.")
            if _conn_get(conn, models.Skill, "skills", "skill_id", prerequisite_id) is None:
                raise NotFoundError(f"Unknown prerequisite skill '{prerequisite_id}'.")

            current_prereqs = sorted(
                r["prerequisite_id"]
                for r in conn.execute("SELECT prerequisite_id FROM skill_prerequisites WHERE skill_id = ?", (skill_id,))
            )
            if prerequisite_id not in current_prereqs:
                return {
                    "skill_id": skill_id,
                    "prerequisite_id": prerequisite_id,
                    "removed": False,
                    "skill_version": skill.current_version,
                    "prerequisite_ids": current_prereqs,
                }

            updated_prereqs = [p for p in current_prereqs if p != prerequisite_id]
            current_sv = _conn_get(
                conn, models.SkillVersion, "skill_versions", "skill_version_id", f"{skill_id}@{skill.current_version}"
            )
            next_version = skill.current_version + 1
            updated_skill = skill.model_copy(
                update={"current_version": next_version, "author": agent_client, "updated_at": now_iso}
            )
            new_sv = models.SkillVersion(
                skill_version_id=f"{skill_id}@{next_version}",
                skill_id=skill_id,
                version=next_version,
                objectives=current_sv.objectives if current_sv else [ObjectiveKind.CONCEPTUAL],
                prerequisite_ids=updated_prereqs,
                sources=current_sv.sources if current_sv else [],
                misconceptions=current_sv.misconceptions if current_sv else [],
                content_hash=compute_content_hash(
                    {
                        "skill_id": skill_id,
                        "version": next_version,
                        "prerequisite_ids": updated_prereqs,
                    }
                ),
            )
            conn.execute(
                "DELETE FROM skill_prerequisites WHERE skill_id = ? AND prerequisite_id = ?",
                (skill_id, prerequisite_id),
            )
            _upsert(conn, updated_skill)
            _upsert(conn, new_sv)

        self.store.append(
            DomainEvent(
                event_type=EventType.PREREQUISITE_UPDATED,
                learner_id=learner.learner_id,
                payload={
                    "skill_id": skill_id,
                    "prerequisite_id": prerequisite_id,
                    "action": "removed",
                    "skill_version": next_version,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"prereq-remove:{skill_id}:{prerequisite_id}:{next_version}",
            )
        )
        return {
            "skill_id": skill_id,
            "prerequisite_id": prerequisite_id,
            "removed": True,
            "skill_version": next_version,
            "prerequisite_ids": updated_prereqs,
        }

    def create_exercise(
        self,
        *,
        agent_client: str,
        skill_id: str,
        exercise_id: str,
        kind: str | ExerciseKind,
        prompt: str,
        prompt_vi: str | None = None,
        difficulty: int = 2,
        expected_minutes: int = 15,
        runner: str = "manual",
        starter_files: Mapping[str, str] | None = None,
        starter_code: str | None = None,
        file_allowlist: list[str] | None = None,
        public_tests: list[dict[str, Any]] | None = None,
        hidden_tests: list[dict[str, Any]] | None = None,
        reference_solution: Mapping[str, str] | None = None,
        negative_solution: Mapping[str, str] | None = None,
        hints: Mapping[str, str] | None = None,
        rubric_criteria: list[str | Mapping[str, Any]] | None = None,
        simulation_label: str | None = None,
        limits: Mapping[str, int] | None = None,
    ) -> dict[str, Any]:
        """Author and quarantine-validate an exercise for a skill. Tests freeze by hash; updates create a new version."""
        agent_client = _require_agent_client(agent_client)
        exercise_id = _validate_slug(exercise_id, field="exercise_id")
        skill = self.repo.get(models.Skill, skill_id)
        if skill is None:
            raise NotFoundError(f"Unknown skill '{skill_id}'.")

        try:
            kind_enum = kind if isinstance(kind, ExerciseKind) else ExerciseKind(kind)
        except ValueError as exc:
            raise ValidationError(f"Unsupported exercise kind '{kind}'.") from exc

        clean_prompt = _bounded_text(prompt, field="prompt", limit=MAX_EXERCISE_PROMPT_CHARS, required=True)
        clean_prompt_vi = (
            _bounded_text(prompt_vi, field="prompt_vi", limit=MAX_EXERCISE_PROMPT_CHARS)
            if prompt_vi is not None
            else None
        )
        if not isinstance(difficulty, int) or isinstance(difficulty, bool) or not 1 <= difficulty <= 5:
            raise ValidationError("difficulty must be an integer between 1 and 5.")
        if (
            not isinstance(expected_minutes, int)
            or isinstance(expected_minutes, bool)
            or not 1 <= expected_minutes <= 240
        ):
            raise ValidationError("expected_minutes must be an integer between 1 and 240.")

        clean_runner = _bounded_text(runner, field="runner", limit=40, required=True)

        clean_starter_files = (
            _validate_files_map(starter_files, field="starter_files", require_relative=True)
            if starter_files is not None
            else {}
        )
        clean_ref_solution = (
            _validate_files_map(reference_solution, field="reference_solution", require_relative=True)
            if reference_solution is not None
            else None
        )
        clean_neg_solution = (
            _validate_files_map(negative_solution, field="negative_solution", require_relative=True)
            if negative_solution is not None
            else None
        )

        if file_allowlist is not None:
            if len(file_allowlist) > MAX_FILE_ALLOWLIST_ENTRIES:
                raise ValidationError(f"file_allowlist accepts at most {MAX_FILE_ALLOWLIST_ENTRIES} entries.")
            clean_allowlist = [str(validate_relative_path(p)) for p in file_allowlist]
        elif clean_starter_files:
            clean_allowlist = sorted(clean_starter_files.keys())
        elif clean_ref_solution:
            clean_allowlist = sorted(clean_ref_solution.keys())
        else:
            clean_allowlist = []
        if len(clean_allowlist) > MAX_FILE_ALLOWLIST_ENTRIES:
            raise ValidationError(f"file_allowlist accepts at most {MAX_FILE_ALLOWLIST_ENTRIES} entries.")

        if starter_code is not None:
            clean_starter_code: str | None = _bounded_text(
                starter_code, field="starter_code", limit=MAX_SUBMISSION_BYTES
            )
            if not clean_starter_files and clean_allowlist:
                clean_starter_files = {clean_allowlist[0]: clean_starter_code}
        elif clean_starter_files:
            entry = clean_allowlist[0] if clean_allowlist and clean_allowlist[0] in clean_starter_files else sorted(clean_starter_files)[0]
            clean_starter_code = clean_starter_files[entry]
        else:
            clean_starter_code = None

        raw_public = list(public_tests or [])
        raw_hidden = list(hidden_tests or [])
        if len(raw_public) + len(raw_hidden) > MAX_TEST_CASES:
            raise ValidationError(f"At most {MAX_TEST_CASES} total test cases are allowed.")
        for label, suite in (("public_tests", raw_public), ("hidden_tests", raw_hidden)):
            for item in suite:
                if not isinstance(item, dict):
                    raise ValidationError(
                        f"Every entry in {label} must be an inline test object (file path references are rejected)."
                    )
                try:
                    case_bytes = len(json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf-8"))
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"Every entry in {label} must be JSON-serializable.") from exc
                if case_bytes > MAX_TEST_CASE_BYTES:
                    raise ValidationError(f"A test case in {label} is too large (max {MAX_TEST_CASE_BYTES} bytes).")

        clean_hints: dict[str, str] = {}
        valid_hint_keys = {HintLevel.H1.value, HintLevel.H2.value, HintLevel.H3.value, HintLevel.H4.value}
        for key, text in (hints or {}).items():
            if key not in valid_hint_keys:
                raise ValidationError(f"Hint key '{key}' must be one of {sorted(valid_hint_keys)}.")
            clean_hints[key] = _bounded_text(text, field=f"hints[{key}]", limit=MAX_EXERCISE_PROMPT_CHARS, required=True)

        criteria_items: list[dict[str, Any]] = []
        raw_criteria = list(rubric_criteria or [])
        if len(raw_criteria) > MAX_PROPOSAL_CRITERIA:
            raise ValidationError(f"At most {MAX_PROPOSAL_CRITERIA} rubric criteria are accepted.")
        for idx, raw_crit in enumerate(raw_criteria, start=1):
            if isinstance(raw_crit, str):
                criteria_items.append(
                    {
                        "id": f"c{idx}",
                        "text": _bounded_text(raw_crit, field="rubric_criteria", limit=500, required=True),
                        "mandatory": True,
                    }
                )
            elif isinstance(raw_crit, Mapping):
                cid = _bounded_text(str(raw_crit.get("id") or f"c{idx}"), field="criterion id", limit=80, required=True)
                ctext = _bounded_text(str(raw_crit.get("text") or ""), field="criterion text", limit=500, required=True)
                criteria_items.append({"id": cid, "text": ctext, "mandatory": bool(raw_crit.get("mandatory", True))})
            else:
                raise ValidationError("Each rubric criterion must be a string or {id, text, mandatory?} object.")
        rubric = {"version": "1", "criteria": criteria_items}

        clean_limits: dict[str, int] = {}
        max_caps = {
            "wall_seconds": max(self.config.runner.wall_seconds, self.config.runner.rust_wall_seconds),
            "memory_mib": max(self.config.runner.memory_mib, self.config.runner.rust_memory_mib),
            "pids_limit": self.config.runner.pids_limit,
            "max_output_kib": self.config.runner.max_output_kib,
        }
        for k, v in (limits or {}).items():
            if k not in max_caps:
                raise ValidationError(f"Unsupported runner limit '{k}'. Allowed: {sorted(max_caps)}.")
            if not isinstance(v, int) or isinstance(v, bool) or v < 1 or v > max_caps[k]:
                raise ValidationError(f"Limit '{k}' must be an integer in 1..{max_caps[k]}.")
            clean_limits[k] = v

        # Resolve trusted template and derive verification_kind authoritatively inside FORGE.
        probe = models.ExerciseVersion(
            exercise_version_id=f"{exercise_id}@probe",
            exercise_id=exercise_id,
            skill_id=skill_id,
            skill_version=skill.current_version,
            version=1,
            kind=kind_enum,
            difficulty=difficulty,
            expected_minutes=expected_minutes,
            runner=clean_runner,
            verification_kind=VerificationKind.RUBRIC_ONLY,
            prompt=clean_prompt,
            fixture_hash="",
            test_hash="",
            rubric_hash="",
        )
        template = resolve_trusted_template(probe)
        verification_kind = _TEMPLATE_VERIFICATION_KIND[template]
        clean_sim_label = (
            _bounded_text(simulation_label, field="simulation_label", limit=200)
            if simulation_label is not None
            else None
        )
        if verification_kind == VerificationKind.SIMULATED_ENVIRONMENT and not clean_sim_label:
            raise ValidationError(f"Simulated runner '{clean_runner}' requires a non-empty simulation_label.")

        fixture_hash = compute_content_hash(
            {
                "starter_code": clean_starter_code,
                "starter_files": clean_starter_files,
                "file_allowlist": clean_allowlist,
                "entry_command_template": template,
                "limits": clean_limits,
            }
        )
        test_hash = compute_content_hash([raw_public, raw_hidden])
        rubric_hash = compute_content_hash(rubric)

        existing_versions = sorted(
            (ex for ex in self.repo.list(models.ExerciseVersion) if ex.exercise_id == exercise_id),
            key=lambda item: item.version,
        )
        superseded_version_id: str | None = None
        if existing_versions:
            latest = existing_versions[-1]
            if (
                latest.skill_id == skill_id
                and latest.kind == kind_enum
                and latest.prompt == clean_prompt
                and latest.runner == clean_runner
                and latest.fixture_hash == fixture_hash
                and latest.test_hash == test_hash
                and latest.rubric_hash == rubric_hash
            ):
                return {
                    **_public_exercise_dict(latest),
                    "created": False,
                    "superseded_version_id": None,
                    "quarantine_checks": ["unchanged_existing_version"],
                }
            next_version = latest.version + 1
            superseded_version_id = latest.exercise_version_id
        else:
            next_version = 1

        now_iso = _now_iso()
        candidate = models.ExerciseVersion(
            exercise_version_id=f"{exercise_id}@{next_version}",
            exercise_id=exercise_id,
            skill_id=skill_id,
            skill_version=skill.current_version,
            version=next_version,
            kind=kind_enum,
            difficulty=difficulty,
            expected_minutes=expected_minutes,
            runner=clean_runner,
            verification_kind=verification_kind,
            simulation_label=clean_sim_label,
            prompt=clean_prompt,
            prompt_vi=clean_prompt_vi,
            starter_code=clean_starter_code,
            hints=clean_hints,
            rubric=rubric,
            fixture_hash=fixture_hash,
            test_hash=test_hash,
            rubric_hash=rubric_hash,
            quarantine_status="quarantined",
            is_diagnostic=(kind_enum == ExerciseKind.DIAGNOSTIC),
            is_transfer=(kind_enum == ExerciseKind.TRANSFER),
            is_recall=(kind_enum == ExerciseKind.RECALL),
            origin=ContentOrigin.AGENT,
            author=agent_client,
            file_allowlist=clean_allowlist,
            entry_command_template=template,
            limits=clean_limits,
            starter_files=clean_starter_files,
            public_tests=raw_public,
            protected_tests=raw_hidden,
            reference_solution=clean_ref_solution,
            created_at=now_iso,
        )

        report = validate_exercise_quarantine(
            candidate,
            None,
            self.controller,
            config=self.config.runner,
            solution_files=clean_ref_solution,
            negative_solution_files=clean_neg_solution,
        )
        validated = candidate.model_copy(update={"quarantine_status": "validated"})
        self.repo.upsert(validated)

        learner = self.ensure_learner()
        self.store.append(
            DomainEvent(
                event_type=EventType.EXERCISE_AUTHORED,
                learner_id=learner.learner_id,
                payload={
                    "exercise_version_id": validated.exercise_version_id,
                    "exercise_id": validated.exercise_id,
                    "version": validated.version,
                    "skill_id": skill_id,
                    "kind": kind_enum.value,
                    "runner": template,
                    "test_hash": test_hash,
                    "superseded_version_id": superseded_version_id,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"exercise-authored:{validated.exercise_version_id}",
            )
        )
        return {
            **_public_exercise_dict(validated),
            "created": True,
            "superseded_version_id": superseded_version_id,
            "quarantine_checks": report.checks,
        }

    def set_learning_objectives(
        self,
        *,
        agent_client: str,
        objectives: list[Mapping[str, Any]],
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Set structured learning objectives (goal -> skill_ids) on the learner profile or active session."""
        agent_client = _require_agent_client(agent_client)
        if not isinstance(objectives, list) or len(objectives) > MAX_OBJECTIVES:
            raise ValidationError(f"objectives must be a list of at most {MAX_OBJECTIVES} entries.")

        known_skills = {s.skill_id for s in self.repo.list(models.Skill)}
        now_iso = _now_iso()
        parsed: list[LearningObjective] = []
        all_skill_ids: list[str] = []
        for raw in objectives:
            if not isinstance(raw, Mapping):
                raise ValidationError("Each objective must be an object with 'goal' and 'skill_ids'.")
            goal = _bounded_text(str(raw.get("goal", "")), field="goal", limit=500, required=True)
            raw_sids = raw.get("skill_ids")
            if not isinstance(raw_sids, list) or not raw_sids:
                raise ValidationError("Each objective requires a non-empty list of skill_ids.")
            deduped: list[str] = []
            for sid in raw_sids:
                if not isinstance(sid, str) or sid not in known_skills:
                    raise NotFoundError(f"Unknown skill '{sid}' in learning objectives.")
                if sid not in deduped:
                    deduped.append(sid)
                if sid not in all_skill_ids:
                    all_skill_ids.append(sid)
            parsed.append(
                LearningObjective(
                    goal=goal,
                    skill_ids=deduped,
                    author=agent_client,
                    updated_at=now_iso,
                )
            )

        learner = self.ensure_learner()
        with self.db.transaction() as conn:
            # Re-check inside the write lock: a concurrent purge may have removed a skill since validation.
            for sid in all_skill_ids:
                if conn.execute("SELECT 1 FROM skills WHERE skill_id = ?", (sid,)).fetchone() is None:
                    raise NotFoundError(f"Unknown skill '{sid}' in learning objectives.")
            if session_id is not None:
                session = _conn_get(conn, models.Session, "sessions", "session_id", session_id)
                if session is None:
                    raise NotFoundError(f"Unknown session '{session_id}'.")
                if session.state != SessionState.ACTIVE:
                    raise StateTransitionError(
                        f"Session '{session_id}' is {session.state.value} and closed to changes."
                    )
                _upsert(
                    conn,
                    session.model_copy(
                        update={
                            "learning_objectives": parsed,
                            "agent_client": agent_client,
                            "updated_at": now_iso,
                        }
                    ),
                )
                scope = "session"
            else:
                current_learner = _conn_get(conn, models.Learner, "learners", "learner_id", learner.learner_id)
                assert current_learner is not None
                _upsert(conn, current_learner.model_copy(update={"learning_objectives": parsed}))
                scope = "learner"

        self.store.append(
            DomainEvent(
                event_type=EventType.OBJECTIVES_UPDATED,
                learner_id=learner.learner_id,
                payload={
                    "scope": scope,
                    "session_id": session_id,
                    "count": len(parsed),
                    "skill_ids": all_skill_ids,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"objectives:{scope}:{session_id or learner.learner_id}:{uuid.uuid4().hex[:12]}",
            )
        )
        return {
            "scope": scope,
            "session_id": session_id,
            "learning_objectives": [obj.model_dump(mode="json") for obj in parsed],
        }

    @staticmethod
    def _plan_preloaded_purge(conn: sqlite3.Connection) -> dict[str, Any]:
        """Compute what a purge would delete; callers hold a consistent snapshot (write lock for apply)."""
        preloaded_skills = {
            row["skill_id"] for row in conn.execute("SELECT skill_id FROM skills WHERE origin = 'legacy_pack'")
        }
        preloaded_exercises = {
            row["exercise_version_id"]: row["skill_id"]
            for row in conn.execute(
                "SELECT exercise_version_id, skill_id FROM exercise_versions WHERE origin = 'legacy_pack'"
            )
        }

        kept_skills: set[str] = set()
        kept_exercises: set[str] = set()

        # 1. Attempts (and grades joined to attempts)
        for row in conn.execute("SELECT DISTINCT skill_id, exercise_version_id FROM attempts"):
            kept_skills.add(row["skill_id"])
            kept_exercises.add(row["exercise_version_id"])
        for row in conn.execute(
            """SELECT DISTINCT a.skill_id, a.exercise_version_id
               FROM grades g JOIN attempts a ON a.attempt_id = g.attempt_id"""
        ):
            kept_skills.add(row["skill_id"])
            kept_exercises.add(row["exercise_version_id"])

        # 2. Reviews, project mappings, and mastery views
        for table in ("reviews", "project_skills", "mastery_views"):
            for row in conn.execute(f"SELECT DISTINCT skill_id FROM {table}"):
                kept_skills.add(row["skill_id"])

        # 3. Learning events (excluding ContentPurged audit records so repeated runs stay idempotent)
        for row in conn.execute(
            "SELECT payload FROM learning_events WHERE event_type != ?",
            (EventType.CONTENT_PURGED.value,),
        ):
            payload = json.loads(row["payload"])
            if isinstance(payload.get("skill_id"), str):
                kept_skills.add(payload["skill_id"])
            if isinstance(payload.get("exercise_version_id"), str):
                kept_exercises.add(payload["exercise_version_id"])

        # 4. Never cascade-delete a preloaded skill that still owns an agent-authored exercise
        for row in conn.execute("SELECT DISTINCT skill_id FROM exercise_versions WHERE origin = 'agent'"):
            kept_skills.add(row["skill_id"])

        # 5. Learning objectives (learner + sessions) and session task plans still point at skills/exercises
        for table in ("learners", "sessions"):
            for row in conn.execute(f"SELECT learning_objectives FROM {table}"):
                for objective in json.loads(row["learning_objectives"]):
                    kept_skills.update(sid for sid in objective.get("skill_ids", []) if isinstance(sid, str))
        for row in conn.execute("SELECT task_plan FROM sessions"):
            for task in json.loads(row["task_plan"]):
                if isinstance(task, dict):
                    if isinstance(task.get("skill_id"), str):
                        kept_skills.add(task["skill_id"])
                    if isinstance(task.get("exercise_version_id"), str):
                        kept_exercises.add(task["exercise_version_id"])

        # 6. Any kept exercise requires keeping its parent skill
        for evid in list(kept_exercises):
            parent_skill = preloaded_exercises.get(evid)
            if parent_skill is not None:
                kept_skills.add(parent_skill)

        # 7. Prerequisites of any skill that survives must survive (fixpoint over the edge table)
        edges = [(r["skill_id"], r["prerequisite_id"]) for r in conn.execute(
            "SELECT skill_id, prerequisite_id FROM skill_prerequisites"
        )]
        surviving = {
            row["skill_id"] for row in conn.execute("SELECT skill_id FROM skills WHERE origin != 'legacy_pack'")
        } | kept_skills
        grew = True
        while grew:
            grew = False
            for dependent, prereq in edges:
                if dependent in surviving and prereq not in surviving:
                    surviving.add(prereq)
                    kept_skills.add(prereq)
                    grew = True

        kept_preloaded_skills = sorted(preloaded_skills & kept_skills)
        delete_skills = sorted(preloaded_skills - kept_skills)
        kept_preloaded_exercises = sorted(set(preloaded_exercises) & kept_exercises)
        # Untouched exercises include both ones on deleted skills and untouched ones on kept skills.
        delete_exercises = sorted(set(preloaded_exercises) - kept_exercises)

        # Orphaned pack_doc sources not referenced by any kept skill_version
        kept_source_ids: set[str] = set()
        all_remaining_skills = {
            row["skill_id"] for row in conn.execute("SELECT skill_id FROM skills WHERE origin != 'legacy_pack'")
        } | set(kept_preloaded_skills)
        if all_remaining_skills:
            placeholders = ", ".join("?" for _ in all_remaining_skills)
            for row in conn.execute(
                f"SELECT sources FROM skill_versions WHERE skill_id IN ({placeholders})",
                tuple(sorted(all_remaining_skills)),
            ):
                for origin in json.loads(row["sources"]):
                    if isinstance(origin, str):
                        kept_source_ids.add(origin)

        pack_sources = [
            row["source_id"]
            for row in conn.execute(
                "SELECT source_id FROM sources WHERE project_id IS NULL AND source_kind = 'pack_doc'"
            )
        ]
        return {
            "kept_skills": kept_preloaded_skills,
            "delete_skills": delete_skills,
            "kept_exercises": kept_preloaded_exercises,
            "delete_exercises": delete_exercises,
            "delete_sources": sorted(sid for sid in pack_sources if sid not in kept_source_ids),
        }

    @staticmethod
    def _purge_result(plan: dict[str, Any], *, dry_run: bool, backup_path: str | None) -> dict[str, Any]:
        return {
            "dry_run": dry_run,
            "backup_path": backup_path,
            "would_delete" if dry_run else "deleted": {
                "skills": len(plan["delete_skills"]),
                "exercises": len(plan["delete_exercises"]),
                "sources": len(plan["delete_sources"]),
            },
            "kept_legacy_pack": {
                "skills": len(plan["kept_skills"]),
                "exercises": len(plan["kept_exercises"]),
            },
            "delete_skill_ids": plan["delete_skills"],
            "kept_skill_ids": plan["kept_skills"],
            "delete_exercise_version_ids": plan["delete_exercises"],
            "kept_exercise_version_ids": plan["kept_exercises"],
        }

    def purge_preloaded_content(self, *, dry_run: bool = True) -> dict[str, Any]:
        """Safely purge untouched preloaded pack skills/exercises while preserving all rows with learner history."""
        with self.db.connection() as conn:
            plan = self._plan_preloaded_purge(conn)
        has_deletions = bool(plan["delete_skills"] or plan["delete_exercises"] or plan["delete_sources"])
        if dry_run or not has_deletions:
            return self._purge_result(plan, dry_run=dry_run, backup_path=None)

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup_dest = self.forge_home / "backups" / f"pre-purge-preloaded-{stamp}-{uuid.uuid4().hex[:6]}.db"
        backup_info = self.backup_data(backup_dest)

        with self.db.transaction() as conn:
            # Recompute under the write lock: anything started since the first plan (or the backup) is now kept.
            plan = self._plan_preloaded_purge(conn)
            delete_skills = plan["delete_skills"]
            delete_exercises = plan["delete_exercises"]
            delete_sources = plan["delete_sources"]
            result = self._purge_result(plan, dry_run=False, backup_path=backup_info["backup_path"])

            # Re-mark kept preloaded items explicitly as legacy_pack.
            for sid in plan["kept_skills"]:
                conn.execute("UPDATE skills SET origin = 'legacy_pack' WHERE skill_id = ?", (sid,))
            for evid in plan["kept_exercises"]:
                conn.execute(
                    "UPDATE exercise_versions SET origin = 'legacy_pack' WHERE exercise_version_id = ?",
                    (evid,),
                )

            # Delete untouched preloaded exercises first, then untouched preloaded skills (cascades skill_versions & edges).
            for start in range(0, len(delete_exercises), 500):
                batch = delete_exercises[start : start + 500]
                placeholders = ", ".join("?" for _ in batch)
                conn.execute(
                    f"DELETE FROM exercise_versions WHERE exercise_version_id IN ({placeholders})",
                    batch,
                )
            for start in range(0, len(delete_skills), 500):
                batch = delete_skills[start : start + 500]
                placeholders = ", ".join("?" for _ in batch)
                conn.execute(f"DELETE FROM skills WHERE skill_id IN ({placeholders})", batch)
            if delete_sources:
                for start in range(0, len(delete_sources), 500):
                    batch = delete_sources[start : start + 500]
                    placeholders = ", ".join("?" for _ in batch)
                    conn.execute(f"DELETE FROM source_chunks WHERE source_id IN ({placeholders})", batch)
                    conn.execute(f"DELETE FROM sources WHERE source_id IN ({placeholders})", batch)
                conn.execute("INSERT INTO source_chunks_fts(source_chunks_fts) VALUES ('rebuild')")

        kept_preloaded_skills = plan["kept_skills"]
        kept_preloaded_exercises = plan["kept_exercises"]

        learner = self.get_active_learner()
        if learner is not None and (delete_skills or delete_exercises or delete_sources):
            self.store.append(
                DomainEvent(
                    event_type=EventType.CONTENT_PURGED,
                    learner_id=learner.learner_id,
                    payload={
                        "deleted_skills": len(delete_skills),
                        "deleted_exercises": len(delete_exercises),
                        "deleted_sources": len(delete_sources),
                        "kept_skills": len(kept_preloaded_skills),
                        "kept_exercises": len(kept_preloaded_exercises),
                        "backup_path": result["backup_path"],
                    },
                    occurred_at=_now_iso(),
                    idempotency_key=f"content-purged:{stamp}:{uuid.uuid4().hex[:8]}",
                )
            )

        return result

    # ------------------------------------------------------------------
    # Project Laboratory
    # ------------------------------------------------------------------

    def _persist_snapshot_bundle(
        self,
        bundle: Any,
        *,
        learner: models.Learner,
        ticket_text: str | None = None,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        query = (
            ticket_text.strip()
            if ticket_text and ticket_text.strip()
            else " ".join([*bundle.files[:25], *(s.name for s in bundle.symbols[:40])])
        )
        proposed = propose_project_skills(
            bundle,
            self.curriculum,
            query,
            session_id="proj",
        )
        existing_status = {
            ps.project_skill_id: ps.approval_status
            for ps in self.repo.list(models.ProjectSkill)
            if ps.snapshot_id == bundle.snapshot.snapshot_id
        }
        final_skills = [
            ps.model_copy(update={"approval_status": existing_status.get(ps.project_skill_id, ps.approval_status)})
            for ps in proposed
        ]

        with self.db.transaction() as conn:
            _upsert(conn, bundle.project)
            _upsert(conn, bundle.snapshot)
            for ps in final_skills:
                _upsert(conn, ps)

        self.source_index.index_sources(
            bundle.sources,
            project_id=bundle.project.project_id,
            scope="repo_snapshot",
        )
        self.store.append(
            DomainEvent(
                event_type=EventType.SNAPSHOT_IMPORTED,
                learner_id=learner.learner_id,
                payload={
                    "project_id": bundle.project.project_id,
                    "snapshot_id": bundle.snapshot.snapshot_id,
                    "commit_sha": bundle.snapshot.commit_sha,
                    "dirty_hash": bundle.snapshot.dirty_hash,
                    "file_count": bundle.snapshot.file_count,
                    "excluded_count": bundle.snapshot.excluded_count,
                    **_agent_tag(agent_client),
                },
                occurred_at=_now_iso(),
                idempotency_key=f"snapshot:{bundle.snapshot.snapshot_id}:{uuid.uuid4().hex[:8]}",
            )
        )
        return self.get_project(bundle.project.project_id)

    def list_projects(self) -> list[dict[str, Any]]:
        snapshots_by_id = {s.snapshot_id: s for s in self.repo.list(models.Snapshot)}
        skills_by_snap: dict[str, list[models.ProjectSkill]] = {}
        for ps in self.repo.list(models.ProjectSkill):
            skills_by_snap.setdefault(ps.snapshot_id, []).append(ps)

        out: list[dict[str, Any]] = []
        for proj in self.repo.list(models.Project):
            snap = snapshots_by_id.get(proj.latest_snapshot_id) if proj.latest_snapshot_id else None
            ps_list = skills_by_snap.get(snap.snapshot_id, []) if snap else []
            out.append(
                {
                    **proj.model_dump(mode="json"),
                    "snapshot": snap.model_dump(mode="json") if snap else None,
                    "skills_count": len(ps_list),
                    "approved_skills_count": sum(1 for item in ps_list if item.approval_status == "approved"),
                }
            )
        return out

    def add_project(
        self,
        path: Path | str,
        alias: str | None = None,
        ticket_text: str | None = None,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        clean_alias = (
            _bounded_text(alias, field="alias", limit=MAX_ALIAS_CHARS, required=True)
            if alias is not None
            else None
        )
        clean_ticket = (
            _bounded_text(ticket_text, field="ticket_text", limit=MAX_TICKET_CHARS)
            if ticket_text is not None
            else None
        )
        learner = self.ensure_learner()
        bundle = import_project_snapshot(Path(path), root_alias=clean_alias, config=self.config)
        return self._persist_snapshot_bundle(
            bundle, learner=learner, ticket_text=clean_ticket, agent_client=agent_client
        )

    def refresh_project(
        self, project_id: str, ticket_text: str | None = None, agent_client: str | None = None
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        clean_ticket = (
            _bounded_text(ticket_text, field="ticket_text", limit=MAX_TICKET_CHARS)
            if ticket_text is not None
            else None
        )
        learner = self.ensure_learner()
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        bundle = import_project_snapshot(
            Path(project.root_path),
            project_id=project.project_id,
            root_alias=project.root_alias,
            config=self.config,
        )
        return self._persist_snapshot_bundle(
            bundle, learner=learner, ticket_text=clean_ticket, agent_client=agent_client
        )

    def get_project(self, project_id: str) -> dict[str, Any]:
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        snapshot = (
            self.repo.get(models.Snapshot, project.latest_snapshot_id)
            if project.latest_snapshot_id
            else None
        )
        project_skills = (
            [ps for ps in self.repo.list(models.ProjectSkill) if ps.snapshot_id == snapshot.snapshot_id]
            if snapshot
            else []
        )
        decisions = [d for d in self.repo.list(models.Decision) if d.project_id == project_id]
        with self.db.connection() as conn:
            files = [
                row["origin"]
                for row in conn.execute(
                    "SELECT origin FROM sources WHERE project_id = ? ORDER BY origin ASC",
                    (project_id,),
                )
            ]
        stale = False
        if snapshot is not None and Path(project.root_path).is_dir():
            stale = detect_stale_snapshot(Path(project.root_path), snapshot, config=self.config)

        curriculum = self.curriculum
        return {
            "project": project.model_dump(mode="json"),
            "snapshot": snapshot.model_dump(mode="json") if snapshot else None,
            "stale": stale,
            "files": files,
            "project_skills": [
                {
                    **ps.model_dump(mode="json"),
                    "skill_title": curriculum.skills[ps.skill_id].title
                    if ps.skill_id in curriculum.skills
                    else ps.skill_id,
                }
                for ps in project_skills
            ],
            "decisions": [d.model_dump(mode="json") for d in decisions],
        }

    def approve_project_skill(
        self,
        project_id: str,
        project_skill_id: str,
        approved: bool,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        validate_agent_client(agent_client)
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        ps = self.repo.get(models.ProjectSkill, project_skill_id)
        if ps is None:
            raise NotFoundError(f"Unknown project skill '{project_skill_id}'.")
        snap = self.repo.get(models.Snapshot, ps.snapshot_id)
        if snap is None or snap.project_id != project_id:
            raise NotFoundError(f"Project skill '{project_skill_id}' does not belong to project '{project_id}'.")
        updated = mark_project_skill_approval(ps, approved)
        self.repo.upsert(updated)
        return updated.model_dump(mode="json")

    def record_decision(
        self,
        project_id: str,
        question: str,
        chosen_option: str,
        learner_rationale: str,
        alternatives: list[str] | None = None,
        ticket_id: str | None = None,
        verification_links: list[str] | None = None,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        learner = self.ensure_learner()
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        if not project.latest_snapshot_id:
            raise ValidationError(f"Project '{project_id}' has no snapshot; refresh project first.")
        clean_question = _bounded_text(question, field="question", limit=MAX_DECISION_TEXT_CHARS, required=True)
        clean_option = _bounded_text(chosen_option, field="chosen_option", limit=MAX_DECISION_TEXT_CHARS, required=True)
        clean_rationale = _bounded_text(
            learner_rationale, field="learner_rationale", limit=MAX_DECISION_RATIONALE_CHARS, required=True
        )
        clean_ticket = (
            _bounded_text(ticket_id, field="ticket_id", limit=200) if ticket_id is not None else None
        )
        raw_alts = list(alternatives or [])
        if len(raw_alts) > MAX_DECISION_ALTERNATIVES:
            raise ValidationError(f"At most {MAX_DECISION_ALTERNATIVES} decision alternatives are accepted.")
        clean_alts = [
            _bounded_text(a, field="alternative", limit=1000)
            for a in raw_alts
            if isinstance(a, str) and a.strip()
        ]
        raw_links = list(verification_links or [])
        if len(raw_links) > MAX_DECISION_LINKS:
            raise ValidationError(f"At most {MAX_DECISION_LINKS} verification links are accepted.")
        clean_links = [
            _bounded_text(v, field="verification_link", limit=500)
            for v in raw_links
            if isinstance(v, str) and v.strip()
        ]

        decision = models.Decision(
            decision_id=f"dec-{uuid.uuid4().hex[:12]}",
            learner_id=learner.learner_id,
            project_id=project_id,
            snapshot_id=project.latest_snapshot_id,
            ticket_id=clean_ticket,
            question=clean_question,
            chosen_option=clean_option,
            alternatives=clean_alts,
            learner_rationale=clean_rationale,
            verification_links=clean_links,
            created_at=_now_iso(),
        )
        self.repo.upsert(decision)
        self.store.append(
            DomainEvent(
                event_type=EventType.DECISION_RECORDED,
                learner_id=learner.learner_id,
                payload={
                    "decision_id": decision.decision_id,
                    "project_id": project_id,
                    "snapshot_id": project.latest_snapshot_id,
                    **_agent_tag(agent_client),
                },
                occurred_at=decision.created_at,
                idempotency_key=f"decision:{decision.decision_id}",
            )
        )
        return decision.model_dump(mode="json")

    def export_handoff(
        self,
        project_id: str,
        ticket_title: str = "Implementation Handoff",
        problem_statement: str = "",
        predictions: list[str] | None = None,
        permitted_paths: list[str] | None = None,
        acceptance_criteria: list[str] | None = None,
        risks: list[str] | None = None,
    ) -> dict[str, Any]:
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        if not project.latest_snapshot_id:
            raise ValidationError(f"Project '{project_id}' has no snapshot.")
        snapshot = self.repo.get(models.Snapshot, project.latest_snapshot_id)
        assert snapshot is not None
        project_skills = [
            ps for ps in self.repo.list(models.ProjectSkill) if ps.snapshot_id == snapshot.snapshot_id
        ]
        decisions = [d for d in self.repo.list(models.Decision) if d.project_id == project_id]
        problem = problem_statement.strip() or f"Implement verified changes for {project.root_alias}."
        markdown = generate_handoff_markdown(
            project=project,
            snapshot=snapshot,
            ticket_title=ticket_title.strip() or "Implementation Handoff",
            problem_statement=problem,
            approved_skills=project_skills,
            decisions=decisions,
            predictions=list(predictions or []),
            permitted_paths=list(permitted_paths or []),
            acceptance_criteria=list(acceptance_criteria or []),
            risks=list(risks or []),
        )
        return {
            "project_id": project_id,
            "snapshot_id": snapshot.snapshot_id,
            "ticket_title": ticket_title.strip() or "Implementation Handoff",
            "markdown": markdown,
        }

    def import_diff(
        self,
        project_id: str,
        commit_ref: str,
        reported_test_output: str | None = None,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        validate_agent_client(agent_client)
        project = self.repo.get(models.Project, project_id)
        if project is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        if not project.latest_snapshot_id:
            raise ValidationError(f"Project '{project_id}' has no snapshot.")
        snapshot = self.repo.get(models.Snapshot, project.latest_snapshot_id)
        assert snapshot is not None
        project_skills = [
            ps for ps in self.repo.list(models.ProjectSkill) if ps.snapshot_id == snapshot.snapshot_id
        ]
        pkg = import_commit_diff(
            Path(project.root_path),
            commit_ref,
            snapshot=snapshot,
            approved_skills=project_skills,
            reported_test_output=reported_test_output,
        )

        # Ensure dynamically generated transfer_exercise satisfies DB skill_version FK.
        curriculum = self.curriculum
        transfer_ex = pkg.transfer_exercise
        skill_id = transfer_ex.skill_id
        if skill_id not in curriculum.skills and curriculum.topological_order:
            skill_id = curriculum.topological_order[0]
        if skill_id in curriculum.skills:
            skill_ver = curriculum.skills[skill_id].current_version
            transfer_ex = transfer_ex.model_copy(
                update={
                    "skill_id": skill_id,
                    "skill_version": skill_ver,
                    "origin": ContentOrigin.AGENT,
                    "author": agent_client,
                    "created_at": _now_iso(),
                }
            )
            self.repo.upsert(transfer_ex)
            pkg = pkg.model_copy(update={"transfer_exercise": transfer_ex})

        return pkg.model_dump(mode="json")

    # ------------------------------------------------------------------
    # Sessions & Attempts
    # ------------------------------------------------------------------

    def start_session(
        self,
        budget_minutes: int = 60,
        project_id: str | None = None,
        topic: str | None = None,
        override_blocked: bool = False,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        learner = self.ensure_learner()
        if budget_minutes < 1:
            raise ValidationError("Session budget_minutes must be positive.")
        if project_id is not None and self.repo.get(models.Project, project_id) is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")

        now_utc = datetime.now(UTC)
        tz = learner.timezone
        mastery_views = {
            m.skill_id: m for m in self.repo.list(models.MasteryView) if m.learner_id == learner.learner_id
        }
        reviews = {r.skill_id: r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id}

        curriculum = self.curriculum
        if topic is not None:
            if topic not in curriculum.skills:
                raise NotFoundError(f"Unknown skill topic '{topic}'.")
            topic_skills = {topic: curriculum.skills[topic]}
            topic_exercises = {
                evid: ex for evid, ex in _schedulable_exercises(curriculum.exercises).items() if ex.skill_id == topic
            }
            plan = self.scheduler.plan(
                topic_skills,
                mastery_views,
                reviews,
                topic_exercises,
                skill_versions=curriculum.skill_versions,
                budget_minutes=budget_minutes,
                now_utc=now_utc,
                timezone=tz,
                allow_override_blocked=True,
            )
            if not plan.tasks and topic_exercises:
                first_ex = min(topic_exercises.values(), key=lambda e: (e.expected_minutes, e.exercise_version_id))
                plan.tasks.append(
                    {
                        "skill_id": topic,
                        "exercise_version_id": first_ex.exercise_version_id,
                        "expected_minutes": first_ex.expected_minutes,
                        "due": topic in reviews and reviews[topic].state == ReviewState.DUE,
                        "priority": 1.0,
                        "top_factors": [f"Selected topic '{topic}'"],
                    }  # type: ignore[arg-type]
                )
        else:
            project_weights: dict[str, float] = {}
            if project_id is not None:
                proj = self.repo.get(models.Project, project_id)
                if proj and proj.latest_snapshot_id:
                    for ps in self.repo.list(models.ProjectSkill):
                        if ps.snapshot_id == proj.latest_snapshot_id and ps.approval_status != "rejected":
                            project_weights[ps.skill_id] = ps.relevance
            plan = self.scheduler.plan(
                curriculum.skills,
                mastery_views,
                reviews,
                _schedulable_exercises(curriculum.exercises),
                project_skills=project_weights,
                skill_versions=curriculum.skill_versions,
                budget_minutes=budget_minutes,
                now_utc=now_utc,
                timezone=tz,
                allow_override_blocked=override_blocked,
            )

        task_dicts = [t.model_dump(mode="json") if hasattr(t, "model_dump") else dict(t) for t in plan.tasks]
        now_iso = now_utc.isoformat()
        session = models.Session(
            session_id=f"sess-{uuid.uuid4().hex[:12]}",
            learner_id=learner.learner_id,
            project_id=project_id,
            budget_minutes=budget_minutes,
            stage=SessionStage.DIAGNOSE,
            state=SessionState.ACTIVE,
            task_plan=task_dicts,
            started_at=now_iso,
            updated_at=now_iso,
            agent_client=agent_client,
        )
        with self.db.transaction() as conn:
            # Re-check inside the write lock: a concurrent purge may have removed planned skills/exercises.
            for task in task_dicts:
                if conn.execute(
                    "SELECT 1 FROM exercise_versions WHERE exercise_version_id = ? AND skill_id = ?",
                    (task["exercise_version_id"], task["skill_id"]),
                ).fetchone() is None:
                    raise NotFoundError(f"Planned exercise '{task['exercise_version_id']}' no longer exists.")
            if topic is not None and conn.execute(
                "SELECT 1 FROM skills WHERE skill_id = ?", (topic,)
            ).fetchone() is None:
                raise NotFoundError(f"Unknown skill topic '{topic}'.")
            if project_id is not None and conn.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone() is None:
                raise NotFoundError(f"Unknown project '{project_id}'.")
            _upsert(conn, session)
        return {
            "session": session.model_dump(mode="json"),
            "exercises": [
                _public_exercise_dict(self._resolve_exercise(t["exercise_version_id"]))
                for t in task_dicts
            ],
        }

    def _require_session(self, session_id: str) -> models.Session:
        session = self.repo.get(models.Session, session_id)
        if session is None:
            raise NotFoundError(f"Unknown session '{session_id}'.")
        return session

    def _require_open_session(self, session_id: str) -> models.Session:
        session = self._require_session(session_id)
        if session.state != SessionState.ACTIVE:
            raise StateTransitionError(
                f"Session '{session_id}' is {session.state.value} and closed to changes."
            )
        return session

    def _touch_session(self, session_id: str | None, agent_client: str | None) -> None:
        """Remember which external agent last acted on an open session."""
        if session_id is None or agent_client is None:
            return
        session = self.repo.get(models.Session, session_id)
        if session is None or session.state != SessionState.ACTIVE:
            return
        self.repo.upsert(session.model_copy(update={"agent_client": agent_client, "updated_at": _now_iso()}))

    def get_session(self, session_id: str) -> dict[str, Any]:
        """Return everything a different agent needs to resume without shared chat history."""
        session = self._require_session(session_id)
        attempts = [a for a in self.repo.list(models.Attempt) if a.session_id == session_id]
        attempt_ids = {a.attempt_id for a in attempts}
        grades = sorted(
            (g for g in self.repo.list(models.Grade) if g.attempt_id in attempt_ids),
            key=lambda g: (g.created_at, g.grade_id),
        )
        return {
            "session": session.model_dump(mode="json"),
            "objectives": session.task_plan,
            "learning_objectives": [obj.model_dump(mode="json") for obj in session.learning_objectives],
            "attempts": [a.model_dump(mode="json") for a in attempts],
            "completed_activities": [
                {
                    "attempt_id": a.attempt_id,
                    "exercise_version_id": a.exercise_version_id,
                    "skill_id": a.skill_id,
                    "mode": a.mode.value,
                    "state": a.state.value,
                }
                for a in attempts
                if a.state in _SUBMITTED_STATES
            ],
            "assistance_history": [
                {
                    "attempt_id": a.attempt_id,
                    "mode": a.mode.value,
                    "is_assisted": a.is_assisted,
                    "highest_hint_level": a.highest_hint_level.value,
                    "solution_revealed": a.solution_revealed,
                    "hints": a.hint_history,
                }
                for a in attempts
            ],
            "assessments": [g.model_dump(mode="json") for g in grades],
            "agent_client": session.agent_client,
            "context_summary": session.context_summary,
        }

    def advance_session_stage(
        self,
        session_id: str,
        target_stage: str | SessionStage,
        allow_skip: bool = False,
        complete: bool = False,
        agent_client: str | None = None,
        context_summary: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        session = self._require_open_session(session_id)
        stage_enum = target_stage if isinstance(target_stage, SessionStage) else SessionStage(target_stage)
        next_stage = transition_session_stage(session.stage, stage_enum, allow_skip=allow_skip)
        now_iso = _now_iso()
        update: dict[str, Any] = {
            "stage": next_stage,
            "state": SessionState.COMPLETED if complete else session.state,
            "updated_at": now_iso,
            "completed_at": now_iso if complete else session.completed_at,
            "agent_client": agent_client or session.agent_client,
        }
        if context_summary is not None:
            update["context_summary"] = _bounded_text(
                context_summary, field="context_summary", limit=MAX_CONTEXT_SUMMARY_CHARS
            )
        updated = session.model_copy(update=update)
        self.repo.upsert(updated)
        return updated.model_dump(mode="json")

    def record_session_context(self, session_id: str, agent_client: str, context_summary: str) -> dict[str, Any]:
        """Store the acting agent's handoff note (untrusted data) so another agent can resume."""
        agent_client = validate_agent_client(agent_client)
        if agent_client is None:
            raise ValidationError("agent_client is required.")
        summary = _bounded_text(context_summary, field="context_summary", limit=MAX_CONTEXT_SUMMARY_CHARS)
        session = self._require_open_session(session_id)
        updated = session.model_copy(
            update={"agent_client": agent_client, "context_summary": summary, "updated_at": _now_iso()}
        )
        self.repo.upsert(updated)
        return updated.model_dump(mode="json")

    def start_attempt(
        self,
        exercise_version_id: str,
        mode: str | AssistanceMode = AssistanceMode.PRACTICE,
        session_id: str | None = None,
        self_attestation: str | SelfAttestation = SelfAttestation.UNKNOWN,
        docs_policy: str = "none",
        assessment_kind: str = "practice",
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        if assessment_kind not in VALID_ASSESSMENT_KINDS:
            raise ValidationError(
                f"Invalid assessment_kind '{assessment_kind}'. Must be one of {sorted(VALID_ASSESSMENT_KINDS)}."
            )
        docs_policy = _bounded_text(docs_policy, field="docs_policy", limit=120) or "none"
        learner = self.ensure_learner()
        exercise = self._resolve_exercise(exercise_version_id)
        mode_enum = mode if isinstance(mode, AssistanceMode) else AssistanceMode(mode)
        attestation_enum = (
            self_attestation
            if isinstance(self_attestation, SelfAttestation)
            else SelfAttestation(self_attestation)
        )

        project_id: str | None = None
        if session_id is not None:
            session = self._require_open_session(session_id)
            if session.learner_id != learner.learner_id:
                raise ValidationError("Session belongs to another learner.")
            project_id = session.project_id

        prior_revealed = any(
            a.learner_id == learner.learner_id
            and a.exercise_version_id == exercise.exercise_version_id
            and a.solution_revealed
            for a in self.repo.list(models.Attempt)
        )

        active_state = transition_attempt_state(AttemptState.CREATED, AttemptState.ACTIVE)
        now_iso = _now_iso()
        attempt = models.Attempt(
            attempt_id=f"att-{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            learner_id=learner.learner_id,
            exercise_version_id=exercise.exercise_version_id,
            skill_id=exercise.skill_id,
            mode=mode_enum,
            is_assisted=(mode_enum == AssistanceMode.TUTOR or prior_revealed),
            solution_revealed=prior_revealed,
            state=active_state,
            draft_content=exercise.starter_code or "",
            self_attestation=attestation_enum,
            docs_policy=docs_policy,
            assessment_kind=assessment_kind,
            created_at=now_iso,
            updated_at=now_iso,
        )
        self.repo.upsert(attempt)
        self.store.append(
            DomainEvent(
                event_type=EventType.ATTEMPT_STARTED,
                learner_id=learner.learner_id,
                payload={
                    "attempt_id": attempt.attempt_id,
                    "session_id": session_id,
                    "project_id": project_id,
                    "exercise_version_id": exercise.exercise_version_id,
                    "skill_id": exercise.skill_id,
                    "mode": mode_enum.value,
                    "is_assisted": attempt.is_assisted,
                    "self_attestation": attestation_enum.value,
                    "docs_policy": docs_policy,
                    "assessment_kind": assessment_kind,
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"attempt-started:{attempt.attempt_id}",
            )
        )
        self._touch_session(session_id, agent_client)
        return {
            "attempt": attempt.model_dump(mode="json"),
            "exercise": _public_exercise_dict(exercise),
        }

    def get_attempt(self, attempt_id: str) -> dict[str, Any]:
        attempt = self.repo.get(models.Attempt, attempt_id)
        if attempt is None:
            raise NotFoundError(f"Unknown attempt '{attempt_id}'.")
        exercise = self._resolve_exercise(attempt.exercise_version_id)
        runs = [r.model_dump(mode="json") for r in self.repo.list(models.Run) if r.attempt_id == attempt_id]
        grades = [g.model_dump(mode="json") for g in self.repo.list(models.Grade) if g.attempt_id == attempt_id]
        with self._runs_lock:
            is_running = attempt_id in self._active_cancel_events
        return {
            "attempt": attempt.model_dump(mode="json"),
            "exercise": _public_exercise_dict(exercise),
            "runs": runs,
            "grades": grades,
            "running": is_running,
        }

    def save_draft(self, attempt_id: str, draft_content: str, agent_client: str | None = None) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        attempt = self._require_attempt(attempt_id)
        if attempt.session_id is not None:
            self._require_open_session(attempt.session_id)
        ensure_attempt_editable(attempt)
        updated = attempt.model_copy(update={"draft_content": draft_content, "updated_at": _now_iso()})
        self.repo.upsert(updated)
        self._touch_session(attempt.session_id, agent_client)
        return updated.model_dump(mode="json")

    def _require_attempt(self, attempt_id: str) -> models.Attempt:
        attempt = self.repo.get(models.Attempt, attempt_id)
        if attempt is None:
            raise NotFoundError(f"Unknown attempt '{attempt_id}'.")
        return attempt

    def request_attempt_hint(
        self,
        attempt_id: str,
        level: str | HintLevel,
        convert_to_assisted: bool = False,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        attempt = self._require_attempt(attempt_id)
        if attempt.session_id is not None:
            self._require_open_session(attempt.session_id)
        hint_level = level if isinstance(level, HintLevel) else HintLevel(level)
        now_iso = _now_iso()
        updated, info = apply_hint_request(
            attempt,
            hint_level,
            convert_to_assisted=convert_to_assisted,
            now_utc=now_iso,
        )
        self.repo.upsert(updated)

        if info["converted_to_assisted"]:
            self.store.append(
                DomainEvent(
                    event_type=EventType.ATTEMPT_CONVERTED_TO_ASSISTED,
                    learner_id=attempt.learner_id,
                    payload={
                        "attempt_id": attempt_id,
                        "skill_id": attempt.skill_id,
                        "exercise_version_id": attempt.exercise_version_id,
                        "reason": "learner_requested_hint",
                        **_agent_tag(agent_client),
                    },
                    occurred_at=now_iso,
                    idempotency_key=f"attempt-assisted:{attempt_id}",
                )
            )

        self.store.append(
            DomainEvent(
                event_type=EventType.HINT_REVEALED,
                learner_id=attempt.learner_id,
                payload={
                    "attempt_id": attempt_id,
                    "skill_id": attempt.skill_id,
                    "exercise_version_id": attempt.exercise_version_id,
                    "level": hint_level.value,
                    "converted_to_assisted": info["converted_to_assisted"],
                    **_agent_tag(agent_client),
                },
                occurred_at=now_iso,
                idempotency_key=f"hint:{attempt_id}:{len(updated.hint_history)}:{hint_level.value}",
            )
        )
        if hint_level == HintLevel.H4:
            self.store.append(
                DomainEvent(
                    event_type=EventType.SOLUTION_REVEALED,
                    learner_id=attempt.learner_id,
                    payload={
                        "attempt_id": attempt_id,
                        "skill_id": attempt.skill_id,
                        "exercise_version_id": attempt.exercise_version_id,
                        **_agent_tag(agent_client),
                    },
                    occurred_at=now_iso,
                    idempotency_key=f"solution-revealed:{attempt_id}",
                )
            )

        self._touch_session(attempt.session_id, agent_client)
        exercise = self._resolve_exercise(attempt.exercise_version_id)
        hint_text = exercise.hints.get(hint_level.value, "")
        if hint_level == HintLevel.H4:
            sol = self._read_solution_text(exercise)
            if sol:
                hint_text = sol

        return {
            "attempt": updated.model_dump(mode="json"),
            "hint_level": hint_level.value,
            "hint_text": hint_text,
            "converted_to_assisted": info["converted_to_assisted"],
            "solution_revealed": updated.solution_revealed,
        }

    def _grade_submission(
        self,
        *,
        attempt: models.Attempt,
        exercise: models.ExerciseVersion,
        run_result: models.Run | None,
        supersedes_grade_id: str | None = None,
    ) -> models.Grade:
        now_iso = _now_iso()
        grade_id = f"grade-{uuid.uuid4().hex[:12]}"
        rubric_version = str(exercise.rubric.get("version", exercise.rubric_hash))
        observed_facts = [
            f"attempt_id={attempt.attempt_id}; mode={attempt.mode.value}; is_assisted={attempt.is_assisted}"
        ]
        if run_result is not None:
            observed_facts.append(
                f"runner_outcome={run_result.outcome.value}; "
                f"passed_tests={run_result.passed_tests}/{run_result.total_tests}; "
                f"verification_kind={run_result.verification_kind.value}"
            )
            test_author = run_result.test_author or exercise.author
            if test_author:
                observed_facts.append(f"test_author={test_author}; test_hash={exercise.test_hash}")
            if run_result.outcome in (RunOutcome.CANCELLED, RunOutcome.INFRA_ERROR):
                return models.Grade(
                    grade_id=grade_id,
                    attempt_id=attempt.attempt_id,
                    rubric_version=rubric_version,
                    evidence=[],
                    result="infra_error",
                    correct=None,
                    uncertainty="high",
                    disagreement_flag=False,
                    provisional=True,
                    feedback=run_result.exit_reason,
                    observed_facts=observed_facts,
                    supersedes_grade_id=supersedes_grade_id,
                    created_at=now_iso,
                    evidence_source=run_result.verification_kind,
                )

            passed = run_result.outcome == RunOutcome.PASSED
            criteria = exercise.rubric.get("criteria", []) if isinstance(exercise.rubric, Mapping) else []
            citations = (
                [models.Citation(source_kind="runner_output", ref=run_result.run_id, span_start=1, span_end=1)]
                if (run_result.stdout_excerpt or run_result.stderr_excerpt)
                else []
            )
            evidence = [
                models.RubricItemResult(
                    criterion_id=str(c.get("id", f"crit-{idx}")),
                    passed=passed,
                    mandatory=bool(c.get("mandatory", True)),
                    rationale=run_result.exit_reason,
                    citations=citations,
                )
                for idx, c in enumerate(criteria, start=1)
                if isinstance(c, Mapping)
            ]
            return models.Grade(
                grade_id=grade_id,
                attempt_id=attempt.attempt_id,
                rubric_version=rubric_version,
                evidence=evidence,
                result="pass" if passed else "fail",
                correct=passed,
                uncertainty="low",
                disagreement_flag=False,
                provisional=False,
                feedback=run_result.exit_reason,
                observed_facts=observed_facts,
                supersedes_grade_id=supersedes_grade_id,
                created_at=now_iso,
                evidence_source=run_result.verification_kind,
            )

        # Qualitative exercise: the grade waits for an external agent's provisional proposal.
        return models.Grade(
            grade_id=grade_id,
            attempt_id=attempt.attempt_id,
            rubric_version=rubric_version,
            result="pending",
            uncertainty="high",
            provisional=True,
            feedback=(
                "Awaiting qualitative assessment. An agent may propose a provisional judgment; "
                "it never awards mastery on its own."
            ),
            observed_facts=[*observed_facts, "assessment=awaiting_agent_proposal"],
            supersedes_grade_id=supersedes_grade_id,
            created_at=now_iso,
        )

    def _mark_evaluation_failed(self, attempt: models.Attempt) -> None:
        failed_state = transition_attempt_state(attempt.state, AttemptState.EVALUATION_FAILED)
        self.repo.upsert(attempt.model_copy(update={"state": failed_state, "updated_at": _now_iso()}))

    def submit_attempt(
        self,
        attempt_id: str,
        submission_content: str | None = None,
        submission_files: Mapping[str, str] | None = None,
        self_attestation: str | SelfAttestation | None = None,
        docs_policy: str | None = None,
        idempotency_key: str | None = None,
        allow_manual_fallback: bool = False,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
        attempt = self._require_attempt(attempt_id)
        exercise = self._resolve_exercise(attempt.exercise_version_id)

        if idempotency_key:
            full_key = f"attempt-submitted:{attempt_id}:{idempotency_key}"
            existing_events = [
                ev
                for ev in self.store.list_events(attempt.learner_id, event_type=EventType.ATTEMPT_SUBMITTED.value)
                if ev.idempotency_key == full_key
            ]
            if existing_events and attempt.state == AttemptState.GRADED:
                runs = [r.model_dump(mode="json") for r in self.repo.list(models.Run) if r.attempt_id == attempt_id]
                grades = [g.model_dump(mode="json") for g in self.repo.list(models.Grade) if g.attempt_id == attempt_id]
                return {
                    "attempt": attempt.model_dump(mode="json"),
                    "run": runs[-1] if runs else None,
                    "grade": grades[-1] if grades else None,
                    "idempotent_replay": True,
                }
        else:
            full_key = f"attempt-submitted:{attempt_id}:{uuid.uuid4().hex[:12]}"

        if attempt.session_id is not None:
            self._require_open_session(attempt.session_id)
        if attempt.state not in (AttemptState.ACTIVE, AttemptState.SUBMITTED, AttemptState.EVALUATION_FAILED):
            raise StateTransitionError(
                f"Attempt '{attempt_id}' in state '{attempt.state.value}' cannot be submitted."
            )

        now_iso = _now_iso()
        entry_file = exercise.file_allowlist[0] if exercise.file_allowlist else "response.md"
        is_executable = resolve_trusted_template(exercise) != "manual"
        if attempt.state == AttemptState.ACTIVE:
            if submission_files is not None:
                files_map = _validate_files_map(
                    submission_files,
                    field="submission_files",
                    require_relative=is_executable,
                )
                raw_text = files_map.get(entry_file) or next(iter(files_map.values()), "")
            else:
                raw_text = (
                    submission_content
                    if submission_content is not None
                    else (
                        attempt.submission_content if attempt.submission_content is not None else attempt.draft_content
                    )
                )
                if len(raw_text.encode("utf-8")) > MAX_SUBMISSION_BYTES:
                    raise ValidationError(f"submission_content exceeds maximum size ({MAX_SUBMISSION_BYTES} bytes).")
                files_map = {entry_file: raw_text}
            if is_executable and exercise.starter_files and _equals_starter(files_map, exercise.starter_files):
                raise ValidationError(
                    "Submission is identical to the starter files; change the code before submitting."
                )
        else:
            # Retry: re-run exactly what was locked at submission, every file of it.
            raw_text = attempt.submission_content or ""
            files_map = dict(attempt.submission_files) if attempt.submission_files else {entry_file: raw_text}

        # Validate the allowlist and materialize the workspace before anything locks the attempt: a rejected
        # submission leaves the attempt resubmittable instead of locking a bad one.
        ws = self.controller.prepare(exercise, files_map) if is_executable else None
        try:
            if attempt.state == AttemptState.ACTIVE:
                digest = hashlib.sha256(
                    json.dumps(sorted(files_map.items()), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                attestation_val = (
                    self_attestation
                    if isinstance(self_attestation, SelfAttestation)
                    else (SelfAttestation(self_attestation) if self_attestation else attempt.self_attestation)
                )
                docs_val = docs_policy if docs_policy is not None else attempt.docs_policy
                sub_state = transition_attempt_state(attempt.state, AttemptState.SUBMITTED)
                attempt = attempt.model_copy(
                    update={
                        "state": sub_state,
                        "submission_content": raw_text,
                        "submission_files": dict(files_map) if is_executable else None,
                        "submission_hash": digest,
                        "self_attestation": attestation_val,
                        "docs_policy": docs_val,
                        "submitted_at": now_iso,
                        "updated_at": now_iso,
                    }
                )
                self.repo.upsert(attempt)
                self.store.append(
                    DomainEvent(
                        event_type=EventType.ATTEMPT_SUBMITTED,
                        learner_id=attempt.learner_id,
                        payload={
                            "attempt_id": attempt.attempt_id,
                            "session_id": attempt.session_id,
                            "skill_id": attempt.skill_id,
                            "exercise_version_id": attempt.exercise_version_id,
                            "submission_hash": digest,
                            "self_attestation": attestation_val.value,
                            "docs_policy": docs_val,
                            "assessment_kind": attempt.assessment_kind,
                            "is_assisted": attempt.is_assisted,
                            **_agent_tag(agent_client),
                        },
                        occurred_at=now_iso,
                        idempotency_key=full_key,
                    )
                )

            eval_state = transition_attempt_state(attempt.state, AttemptState.EVALUATING)
            attempt = attempt.model_copy(update={"state": eval_state, "updated_at": _now_iso()})
            self.repo.upsert(attempt)
        except BaseException:
            _cleanup_workspace(ws)
            raise

        run_obj: models.Run | None = None
        if is_executable:
            cancel_event = threading.Event()
            with self._runs_lock:
                self._active_cancel_events[attempt_id] = cancel_event
            try:
                try:
                    run_obj = self.controller.run(
                        ws,
                        exercise,
                        attempt_id=attempt_id,
                        config=self.config.runner,
                        cancel_event=cancel_event,
                        pack_dir=None,
                    )
                except ExecutionUnavailableError:
                    if not allow_manual_fallback:
                        self._mark_evaluation_failed(attempt)
                        raise
                    run_obj = self.controller.record_manual_fallback(
                        exercise,
                        attempt_id=attempt_id,
                        reason="Isolation runtime unavailable; recorded as manual unverified fallback.",
                    )
                except BaseException:
                    # Never strand the attempt in `evaluating`: record the failure so it can be resubmitted.
                    self._mark_evaluation_failed(attempt)
                    raise
            finally:
                _cleanup_workspace(ws)
                with self._runs_lock:
                    self._active_cancel_events.pop(attempt_id, None)

            if exercise.author is not None and run_obj.test_author is None:
                run_obj = run_obj.model_copy(update={"test_author": exercise.author})

            self.repo.upsert(run_obj)
            self.store.append(
                DomainEvent(
                    event_type=EventType.RUN_COMPLETED,
                    learner_id=attempt.learner_id,
                    payload={
                        "run_id": run_obj.run_id,
                        "attempt_id": attempt_id,
                        "session_id": attempt.session_id,
                        "skill_id": attempt.skill_id,
                        "outcome": run_obj.outcome.value,
                        "verification_kind": run_obj.verification_kind.value,
                        "passed_tests": run_obj.passed_tests,
                        "total_tests": run_obj.total_tests,
                        "test_author": run_obj.test_author,
                        "exercise_origin": exercise.origin.value,
                        "test_hash": exercise.test_hash,
                        **_agent_tag(agent_client),
                    },
                    occurred_at=run_obj.created_at,
                    idempotency_key=f"run-completed:{run_obj.run_id}",
                )
            )

        grade = self._grade_submission(
            attempt=attempt,
            exercise=exercise,
            run_result=run_obj,
        )
        self.repo.upsert(grade)

        target_state = (
            AttemptState.EVALUATION_FAILED if grade.result == "infra_error" else AttemptState.GRADED
        )
        attempt = attempt.model_copy(
            update={
                "state": transition_attempt_state(attempt.state, target_state),
                "updated_at": _now_iso(),
            }
        )
        self.repo.upsert(attempt)

        self.store.append(
            DomainEvent(
                event_type=EventType.GRADE_ACCEPTED,
                learner_id=attempt.learner_id,
                payload={
                    "attempt_id": attempt_id,
                    "session_id": attempt.session_id,
                    "skill_id": attempt.skill_id,
                    "grade": grade.model_dump(mode="json"),
                    "test_author": (run_obj.test_author if run_obj else None) or exercise.author,
                    "exercise_origin": exercise.origin.value,
                    **_agent_tag(agent_client),
                },
                occurred_at=grade.created_at,
                idempotency_key=f"grade-accepted:{grade.grade_id}",
            )
        )

        self._emit_review_event_if_needed(attempt, grade)
        self._replay_learner(attempt.learner_id)
        self._touch_session(attempt.session_id, agent_client)

        learner_views = [
            m.model_dump(mode="json")
            for m in self.repo.list(models.MasteryView)
            if m.learner_id == attempt.learner_id and m.skill_id == attempt.skill_id
        ]
        learner_reviews = [
            r.model_dump(mode="json")
            for r in self.repo.list(models.Review)
            if r.learner_id == attempt.learner_id and r.skill_id == attempt.skill_id
        ]
        return {
            "attempt": attempt.model_dump(mode="json"),
            "run": run_obj.model_dump(mode="json") if run_obj else None,
            "grade": grade.model_dump(mode="json"),
            "mastery": learner_views[0] if learner_views else None,
            "review": learner_reviews[0] if learner_reviews else None,
            "idempotent_replay": False,
        }

    def _emit_review_event_if_needed(self, attempt: models.Attempt, grade: models.Grade) -> None:
        if grade.result not in ("pass", "fail") or grade.correct is None or grade.provisional:
            return
        learner = self.repo.get(models.Learner, attempt.learner_id)
        tz = learner.timezone if learner else self.config.learner.timezone
        assisted = (
            attempt.is_assisted
            or attempt.solution_revealed
            or attempt.highest_hint_level != HintLevel.H0
            or attempt.mode in (AssistanceMode.TUTOR, AssistanceMode.BUILD)
        )
        existing_review = self.repo.get(models.Review, attempt.learner_id, attempt.skill_id)
        prior_graded_exercises = {
            a.exercise_version_id
            for a in self.repo.list(models.Attempt)
            if a.learner_id == attempt.learner_id
            and a.attempt_id != attempt.attempt_id
            and a.state == AttemptState.GRADED
        }
        revealed_exercises = {
            a.exercise_version_id
            for a in self.repo.list(models.Attempt)
            if a.learner_id == attempt.learner_id and a.solution_revealed
        }
        eligible, _ = is_bkt_eligible(
            attempt,
            grade,
            prior_graded_exercises=prior_graded_exercises,
            revealed_exercises=revealed_exercises,
        )

        if attempt.assessment_kind == "delayed_review":
            self.store.append(
                DomainEvent(
                    event_type=EventType.REVIEW_COMPLETED,
                    learner_id=attempt.learner_id,
                    payload={
                        "attempt_id": attempt.attempt_id,
                        "skill_id": attempt.skill_id,
                        "correct": bool(grade.correct),
                        "assisted": assisted,
                        "timezone": tz,
                    },
                    occurred_at=grade.created_at,
                    idempotency_key=f"review-completed:{attempt.attempt_id}:{grade.grade_id}",
                )
            )
        elif eligible and grade.correct is True and existing_review is None:
            scheduled = schedule_review(
                None,
                learner_id=attempt.learner_id,
                skill_id=attempt.skill_id,
                correct=True,
                assisted=False,
                is_review=False,
                now_utc=grade.created_at,
                timezone=tz,
                review_days=self.config.learning.review_days,
            )
            if scheduled is not None:
                self.store.append(
                    DomainEvent(
                        event_type=EventType.REVIEW_SCHEDULED,
                        learner_id=attempt.learner_id,
                        payload={
                            "attempt_id": attempt.attempt_id,
                            **scheduled.model_dump(mode="json"),
                        },
                        occurred_at=grade.created_at,
                        idempotency_key=f"review-scheduled:{attempt.attempt_id}:{grade.grade_id}",
                    )
                )

    def _latest_grade(self, attempt_id: str) -> models.Grade | None:
        grades = sorted(
            (g for g in self.repo.list(models.Grade) if g.attempt_id == attempt_id),
            key=lambda g: (g.created_at, g.grade_id),
        )
        return grades[-1] if grades else None

    def regrade_attempt(
        self,
        attempt_id: str,
        *,
        result: str | None = None,
        feedback: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        attempt = self._require_attempt(attempt_id)
        exercise = self._resolve_exercise(attempt.exercise_version_id)
        eval_state = transition_attempt_state(attempt.state, AttemptState.EVALUATING, regrade=True)
        attempt = attempt.model_copy(update={"state": eval_state, "updated_at": _now_iso()})
        self.repo.upsert(attempt)

        prior_grade = self._latest_grade(attempt_id)
        if result is not None:
            if result not in ("pass", "fail", "provisional"):
                raise ValidationError(f"Unsupported regrade result '{result}'.")
            new_grade = models.Grade(
                grade_id=f"grade-{uuid.uuid4().hex[:12]}",
                attempt_id=attempt_id,
                rubric_version=str(exercise.rubric.get("version", exercise.rubric_hash)),
                evidence=prior_grade.evidence if prior_grade else [],
                result=result,
                correct=True if result == "pass" else (False if result == "fail" else None),
                uncertainty="low" if result in ("pass", "fail") else "high",
                provisional=(result == "provisional"),
                feedback=feedback or f"Regraded as {result}.",
                observed_facts=[
                    *(prior_grade.observed_facts if prior_grade else []),
                    f"regrade_reason={reason or 'manual_regrade'}",
                ],
                supersedes_grade_id=prior_grade.grade_id if prior_grade else None,
                created_at=_now_iso(),
                evidence_source=VerificationKind.LEARNER_SELF_ATTESTATION,
            )
        else:
            runs = sorted(
                (r for r in self.repo.list(models.Run) if r.attempt_id == attempt_id),
                key=lambda r: (r.created_at, r.run_id),
            )
            new_grade = self._grade_submission(
                attempt=attempt,
                exercise=exercise,
                run_result=runs[-1] if runs else None,
                supersedes_grade_id=prior_grade.grade_id if prior_grade else None,
            )
        return self._record_regrade(attempt, new_grade, prior_grade, reason=reason or "regrade")

    def _record_regrade(
        self,
        attempt: models.Attempt,
        new_grade: models.Grade,
        prior_grade: models.Grade | None,
        *,
        reason: str,
        agent_client: str | None = None,
    ) -> dict[str, Any]:
        """Persist a grade that supersedes the prior one, append its events, and replay mastery."""
        self.repo.upsert(new_grade)
        final_state = AttemptState.EVALUATION_FAILED if new_grade.result == "infra_error" else AttemptState.GRADED
        attempt = attempt.model_copy(
            update={"state": transition_attempt_state(attempt.state, final_state), "updated_at": _now_iso()}
        )
        self.repo.upsert(attempt)
        tag = _agent_tag(agent_client)
        if prior_grade is not None:
            self.store.append(
                DomainEvent(
                    event_type=EventType.GRADE_SUPERSEDED,
                    learner_id=attempt.learner_id,
                    payload={
                        "grade_id": prior_grade.grade_id,
                        "superseded_by_grade_id": new_grade.grade_id,
                        "attempt_id": attempt.attempt_id,
                        "skill_id": attempt.skill_id,
                        "reason": reason,
                        **tag,
                    },
                    occurred_at=new_grade.created_at,
                    idempotency_key=f"grade-superseded:{prior_grade.grade_id}:{new_grade.grade_id}",
                )
            )
        self.store.append(
            DomainEvent(
                event_type=EventType.GRADE_ACCEPTED,
                learner_id=attempt.learner_id,
                payload={
                    "attempt_id": attempt.attempt_id,
                    "skill_id": attempt.skill_id,
                    "grade": new_grade.model_dump(mode="json"),
                    **tag,
                },
                occurred_at=new_grade.created_at,
                idempotency_key=f"grade-accepted:{new_grade.grade_id}",
            )
        )
        self._replay_learner(attempt.learner_id)
        self._touch_session(attempt.session_id, agent_client)
        return {
            "attempt": attempt.model_dump(mode="json"),
            "grade": new_grade.model_dump(mode="json"),
            "superseded_grade_id": prior_grade.grade_id if prior_grade else None,
        }

    def _require_proposable_attempt(self, attempt_id: str) -> tuple[models.Attempt, models.Grade]:
        attempt = self._require_attempt(attempt_id)
        if attempt.state == AttemptState.ABANDONED:
            raise StateTransitionError(f"Attempt '{attempt_id}' is abandoned and closed.")
        if attempt.state != AttemptState.GRADED:
            raise StateTransitionError(
                f"Attempt '{attempt_id}' is '{attempt.state.value}'; submit it through FORGE before proposing."
            )
        if attempt.session_id is not None:
            self._require_open_session(attempt.session_id)
        exercise = self._resolve_exercise(attempt.exercise_version_id)
        if resolve_trusted_template(exercise) != "manual":
            raise StateTransitionError(
                f"Attempt '{attempt_id}' is an executable exercise; agent proposals are only allowed for qualitative exercises."
            )
        prior = self._latest_grade(attempt_id)
        if prior is None or not prior.provisional:
            raise StateTransitionError(
                f"Attempt '{attempt_id}' already has a decided grade; proposals only fill pending or "
                "provisional qualitative assessments."
            )
        return attempt, prior

    def propose_assessment(
        self,
        attempt_id: str,
        *,
        agent_client: str,
        result: str,
        feedback: str,
        evidence_source: str = VerificationKind.MODEL_JUDGMENT.value,
        criteria: list[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Store an agent's qualitative judgment as provisional evidence that never moves mastery."""
        agent_client = validate_agent_client(agent_client)
        if agent_client is None:
            raise ValidationError("agent_client is required.")
        try:
            source = VerificationKind(evidence_source)
        except ValueError as exc:
            raise ValidationError(f"Unknown evidence_source '{evidence_source}'.") from exc
        if source not in AGENT_EVIDENCE_SOURCES:
            raise ValidationError(
                f"Agents cannot claim '{source.value}'; only FORGE's runner records verified execution. "
                f"Use one of: {', '.join(sorted(k.value for k in AGENT_EVIDENCE_SOURCES))}."
            )
        if result not in ("pass", "fail"):
            raise ValidationError("result must be 'pass' or 'fail'.")
        text = _bounded_text(feedback, field="feedback", limit=MAX_PROPOSAL_TEXT_CHARS, required=True)
        items = self._parse_proposal_criteria(criteria or [])
        attempt, prior = self._require_proposable_attempt(attempt_id)

        exercise = self._resolve_exercise(attempt.exercise_version_id)
        grade = models.Grade(
            grade_id=f"grade-{uuid.uuid4().hex[:12]}",
            attempt_id=attempt.attempt_id,
            rubric_version=str(exercise.rubric.get("version", exercise.rubric_hash)),
            evidence=items,
            result="provisional",
            correct=result == "pass",
            uncertainty="high",
            provisional=True,
            feedback=text,
            model_opinion=f"{agent_client} proposed '{result}'",
            observed_facts=[f"proposed_by={agent_client}", f"proposed_result={result}"],
            supersedes_grade_id=prior.grade_id,
            created_at=_now_iso(),
            evidence_source=source,
        )
        attempt = attempt.model_copy(
            update={"state": transition_attempt_state(attempt.state, AttemptState.EVALUATING, regrade=True)}
        )
        return self._record_regrade(attempt, grade, prior, reason="agent_proposal", agent_client=agent_client)

    @staticmethod
    def _parse_proposal_criteria(criteria: list[Mapping[str, Any]]) -> list[models.RubricItemResult]:
        if len(criteria) > MAX_PROPOSAL_CRITERIA:
            raise ValidationError(f"At most {MAX_PROPOSAL_CRITERIA} criteria are accepted.")
        items: list[models.RubricItemResult] = []
        for raw in criteria:
            if not isinstance(raw, Mapping) or not isinstance(raw.get("criterion_id"), str):
                raise ValidationError("Each criterion needs a string 'criterion_id' and boolean 'passed'.")
            if not isinstance(raw.get("passed"), bool):
                raise ValidationError("Each criterion needs a string 'criterion_id' and boolean 'passed'.")
            items.append(
                models.RubricItemResult(
                    criterion_id=_bounded_text(raw["criterion_id"], field="criterion_id", limit=120, required=True),
                    passed=raw["passed"],
                    mandatory=bool(raw.get("mandatory", True)),
                    rationale=_bounded_text(
                        str(raw.get("rationale", "")), field="rationale", limit=MAX_PROPOSAL_TEXT_CHARS
                    ),
                )
            )
        return items

    def propose_transfer_exercise(
        self,
        skill_id: str,
        *,
        agent_client: str,
        prompt: str,
        rubric_criteria: list[str] | None = None,
        expected_minutes: int = 15,
        difficulty: int = 3,
    ) -> dict[str, Any]:
        """Store an agent-written transfer exercise as unverified: it can never yield executable mastery."""
        agent_client = validate_agent_client(agent_client)
        if agent_client is None:
            raise ValidationError("agent_client is required.")
        skill = self.curriculum.skills.get(skill_id)
        if skill is None:
            raise NotFoundError(f"Unknown skill '{skill_id}'.")
        text = _bounded_text(prompt, field="prompt", limit=MAX_EXERCISE_PROMPT_CHARS, required=True)
        criteria = [
            _bounded_text(c, field="rubric criterion", limit=500, required=True) for c in (rubric_criteria or [])
        ]
        if len(criteria) > MAX_PROPOSAL_CRITERIA:
            raise ValidationError(f"At most {MAX_PROPOSAL_CRITERIA} rubric criteria are accepted.")
        if not 1 <= expected_minutes <= 240 or not 1 <= difficulty <= 5:
            raise ValidationError("expected_minutes must be 1-240 and difficulty 1-5.")
        digest = hashlib.sha256(json.dumps([skill_id, text, criteria]).encode("utf-8")).hexdigest()
        rubric = {"criteria": [{"id": f"c{i}", "text": c, "mandatory": True} for i, c in enumerate(criteria, 1)]}
        exercise = models.ExerciseVersion(
            exercise_version_id=f"agent-{digest[:12]}@1",
            exercise_id=f"agent-{digest[:12]}",
            skill_id=skill_id,
            skill_version=skill.current_version,
            kind=ExerciseKind.TRANSFER,
            difficulty=difficulty,
            expected_minutes=expected_minutes,
            verification_kind=VerificationKind.MANUAL_UNVERIFIED,
            prompt=text,
            rubric=rubric,
            fixture_hash=digest,
            test_hash=digest,
            rubric_hash=digest,
            quarantine_status=f"unverified:agent:{agent_client}",
            is_transfer=True,
            origin=ContentOrigin.AGENT,
            author=agent_client,
            created_at=_now_iso(),
        )
        self.repo.upsert(exercise)
        return _public_exercise_dict(exercise)

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        with self._runs_lock:
            ev = self._active_cancel_events.get(run_id)
            if ev is None:
                run = self.repo.get(models.Run, run_id)
                if run is not None:
                    ev = self._active_cancel_events.get(run.attempt_id)
        if ev is not None:
            ev.set()
            return {"run_id": run_id, "cancelled": True, "active": True}
        existing_run = self.repo.get(models.Run, run_id)
        if existing_run is not None:
            return {"run_id": run_id, "cancelled": False, "active": False, "outcome": existing_run.outcome.value}
        raise NotFoundError(f"No active or recorded run '{run_id}'.")

    # ------------------------------------------------------------------
    # Retrieval, Reviews, Interviews, Evidence, ML Lab
    # ------------------------------------------------------------------

    def search_sources(
        self,
        query: str,
        *,
        project_id: str | None = None,
        scope: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        chunks = self.source_index.search(query, project_id=project_id, scope=scope, limit=limit)
        return [chunk.model_dump(mode="json") for chunk in chunks]

    def list_due_reviews(self) -> dict[str, Any]:
        learner = self.get_active_learner()
        tz = learner.timezone if learner else self.config.learner.timezone
        today_local = datetime.now(UTC).astimezone(_zone(tz)).date()
        reviews = (
            [r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id]
            if learner
            else []
        )

        curriculum = self.curriculum
        due: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        for rev in sorted(reviews, key=lambda r: (r.due_local_date, r.skill_id)):
            skill = curriculum.skills.get(rev.skill_id)
            recall_ex = next(
                (
                    ex
                    for ex in curriculum.exercises.values()
                    if ex.skill_id == rev.skill_id and (ex.is_recall or ex.kind == ExerciseKind.RECALL)
                ),
                None,
            )
            is_due = rev.state != ReviewState.COMPLETED and review_date(rev, tz) <= today_local
            item = {
                **rev.model_dump(mode="json"),
                "due": is_due,
                "overdue_days": max(0, (today_local - review_date(rev, tz)).days) if is_due else 0,
                "skill_title": skill.title if skill else rev.skill_id,
                "recommended_exercise_version_id": recall_ex.exercise_version_id if recall_ex else None,
            }
            if is_due:
                due.append(item)
            else:
                upcoming.append(item)
        return {
            "timezone": tz,
            "today_local": today_local.isoformat(),
            "due": due,
            "upcoming": upcoming,
        }

    def list_interview_scenarios(self) -> list[dict[str, Any]]:
        curriculum = self.curriculum
        all_exercises = sorted(
            _schedulable_exercises(curriculum.exercises).values(), key=lambda ex: ex.exercise_version_id
        )
        if not all_exercises:
            return []
        definitions: list[tuple[str, str, tuple[ExerciseKind, ...]]] = [
            ("architecture_walkthrough", "Architecture Walkthrough", (ExerciseKind.DIAGNOSTIC, ExerciseKind.SHORT_EXPLANATION)),
            ("design_tradeoffs", "Design Trade-Offs", (ExerciseKind.TRADE_OFF,)),
            ("security_review", "Security & Code Review", (ExerciseKind.CODE_REVIEW,)),
            ("debugging", "Failure Modes & Debugging", (ExerciseKind.DEBUGGING,)),
            ("unfamiliar_code_reading", "Post-Agent Diff & Transfer Verification", (ExerciseKind.TRANSFER, ExerciseKind.PREDICT_OUTPUT)),
            ("fundamentals", "Fundamentals & Evidence Rigor", (ExerciseKind.RECALL,)),
            ("live_coding", "Live Isolated Coding", (ExerciseKind.IMPLEMENTATION, ExerciseKind.CODE_COMPLETION)),
        ]
        scenarios: list[dict[str, Any]] = []
        for scenario_id, label, kinds in definitions:
            ex = next((item for item in all_exercises if item.kind in kinds), None)
            if ex is None:
                continue
            scenarios.append(
                {
                    "scenario_id": scenario_id,
                    "title": label,
                    "exercise_version_id": ex.exercise_version_id,
                    "skill_id": ex.skill_id,
                    "kind": ex.kind.value,
                    "expected_minutes": ex.expected_minutes,
                    "runner": ex.runner,
                    "verification_kind": ex.verification_kind.value,
                    "independent_only": True,
                }
            )
        if not scenarios:
            ex = all_exercises[0]
            scenarios.append(
                {
                    "scenario_id": "general",
                    "title": "General Independent Assessment",
                    "exercise_version_id": ex.exercise_version_id,
                    "skill_id": ex.skill_id,
                    "kind": ex.kind.value,
                    "expected_minutes": ex.expected_minutes,
                    "runner": ex.runner,
                    "verification_kind": ex.verification_kind.value,
                    "independent_only": True,
                }
            )
        return scenarios

    def start_interview(
        self,
        *,
        project_id: str | None = None,
        minutes: int = 20,
        scenario_id: str | None = None,
        topic: str | None = None,
    ) -> dict[str, Any]:
        learner = self.ensure_learner()
        if project_id is not None and self.repo.get(models.Project, project_id) is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")

        scenarios = self.list_interview_scenarios()
        chosen = scenarios[0] if scenarios else None
        if scenario_id:
            chosen = next((s for s in scenarios if s["scenario_id"] == scenario_id), None)
            if chosen is None:
                raise NotFoundError(f"Unknown interview scenario '{scenario_id}'.")

        curriculum = self.curriculum
        schedulable = _schedulable_exercises(curriculum.exercises)
        exercise_version_id: str | None = None
        if topic is not None:
            if topic not in curriculum.skills:
                raise NotFoundError(f"Unknown skill topic '{topic}'.")
            matching = [ex for ex in schedulable.values() if ex.skill_id == topic]
            if matching:
                exercise_version_id = matching[0].exercise_version_id
        elif project_id is not None and scenario_id is None:
            proj = self.repo.get(models.Project, project_id)
            if proj and proj.latest_snapshot_id:
                ps_skills = [
                    ps.skill_id
                    for ps in self.repo.list(models.ProjectSkill)
                    if ps.snapshot_id == proj.latest_snapshot_id and ps.approval_status != "rejected"
                ]
                for sid in ps_skills:
                    matching = [ex for ex in schedulable.values() if ex.skill_id == sid]
                    if matching:
                        exercise_version_id = matching[0].exercise_version_id
                        break

        if exercise_version_id is None and chosen is not None:
            exercise_version_id = str(chosen["exercise_version_id"])
        if exercise_version_id is None:
            raise ValidationError("No interview exercises available.")

        ex = self._resolve_exercise(exercise_version_id)
        now_iso = _now_iso()
        session = models.Session(
            session_id=f"sess-iv-{uuid.uuid4().hex[:10]}",
            learner_id=learner.learner_id,
            project_id=project_id,
            budget_minutes=minutes,
            stage=SessionStage.PRACTICE,
            state=SessionState.ACTIVE,
            task_plan=[
                {
                    "skill_id": ex.skill_id,
                    "exercise_version_id": ex.exercise_version_id,
                    "expected_minutes": ex.expected_minutes,
                    "scenario_id": chosen["scenario_id"] if chosen else "custom",
                }
            ],
            started_at=now_iso,
            updated_at=now_iso,
        )
        self.repo.upsert(session)
        started = self.start_attempt(
            exercise_version_id=ex.exercise_version_id,
            mode=AssistanceMode.INDEPENDENT,
            session_id=session.session_id,
            self_attestation=SelfAttestation.INDEPENDENT,
            docs_policy="none",
            assessment_kind="interview",
        )
        return {
            "session": session.model_dump(mode="json"),
            "scenario": chosen,
            **started,
            "independent_rules": (
                "Independent interview mode: agent hints, generated answers, and solution retrieval are disabled. "
                "Results distinguish verified execution, rubric judgments, and learner declarations."
            ),
        }

    def list_evidence(
        self,
        *,
        project_id: str | None = None,
        skill_id: str | None = None,
    ) -> dict[str, Any]:
        learner = self.get_active_learner()
        if learner is None:
            return {
                "learner": None,
                "events": [],
                "attempts": [],
                "runs": [],
                "grades": [],
                "decisions": [],
                "masteries": [],
                "reviews": [],
                "evaluation": evaluate_learning_effectiveness([], [], {}).model_dump(mode="json"),
            }

        sessions = {s.session_id: s for s in self.repo.list(models.Session) if s.learner_id == learner.learner_id}
        attempts = [a for a in self.repo.list(models.Attempt) if a.learner_id == learner.learner_id]
        if project_id is not None:
            proj_sessions = {sid for sid, s in sessions.items() if s.project_id == project_id}
            attempts = [a for a in attempts if a.session_id in proj_sessions]
        if skill_id is not None:
            attempts = [a for a in attempts if a.skill_id == skill_id]

        attempt_ids = {a.attempt_id for a in attempts}
        runs = [r for r in self.repo.list(models.Run) if r.attempt_id in attempt_ids]
        grades = [g for g in self.repo.list(models.Grade) if g.attempt_id in attempt_ids]
        decisions = [
            d
            for d in self.repo.list(models.Decision)
            if d.learner_id == learner.learner_id and (project_id is None or d.project_id == project_id)
        ]
        masteries = [
            m
            for m in self.repo.list(models.MasteryView)
            if m.learner_id == learner.learner_id and (skill_id is None or m.skill_id == skill_id)
        ]
        reviews = [
            r
            for r in self.repo.list(models.Review)
            if r.learner_id == learner.learner_id and (skill_id is None or r.skill_id == skill_id)
        ]
        events = self.store.list_events(learner.learner_id)
        if project_id is not None or skill_id is not None:
            events = [
                ev
                for ev in events
                if (project_id is None or ev.payload.get("project_id") == project_id or ev.payload.get("attempt_id") in attempt_ids)
                and (skill_id is None or ev.payload.get("skill_id") == skill_id or ev.payload.get("attempt_id") in attempt_ids)
            ]

        all_exercises = {ex.exercise_version_id: ex for ex in self.repo.list(models.ExerciseVersion)}
        evaluation = evaluate_learning_effectiveness(attempts, grades, all_exercises)

        return {
            "learner": learner.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
            "attempts": [a.model_dump(mode="json") for a in attempts],
            "runs": [r.model_dump(mode="json") for r in runs],
            "grades": [g.model_dump(mode="json") for g in grades],
            "decisions": [d.model_dump(mode="json") for d in decisions],
            "masteries": [m.model_dump(mode="json") for m in masteries],
            "reviews": [r.model_dump(mode="json") for r in reviews],
            "evaluation": evaluation.model_dump(mode="json"),
        }

    def export_portfolio(
        self,
        *,
        project_id: str | None = None,
        include_unverified: bool = False,
        redact_secrets: bool = True,
        edited_markdown: str | None = None,
    ) -> dict[str, Any]:
        learner = self.ensure_learner()
        project: models.Project | None = None
        if project_id is not None:
            project = self.repo.get(models.Project, project_id)
            if project is None:
                raise NotFoundError(f"Unknown project '{project_id}'.")

        sessions = {s.session_id: s for s in self.repo.list(models.Session) if s.learner_id == learner.learner_id}
        attempts = [a for a in self.repo.list(models.Attempt) if a.learner_id == learner.learner_id]
        if project_id is not None:
            proj_sessions = {sid for sid, s in sessions.items() if s.project_id == project_id}
            attempts = [a for a in attempts if a.session_id in proj_sessions]

        attempt_ids = {a.attempt_id for a in attempts}
        runs = [r for r in self.repo.list(models.Run) if r.attempt_id in attempt_ids]
        grades = [g for g in self.repo.list(models.Grade) if g.attempt_id in attempt_ids]
        decisions = [
            d
            for d in self.repo.list(models.Decision)
            if d.learner_id == learner.learner_id and (project_id is None or d.project_id == project_id)
        ]
        masteries = [m for m in self.repo.list(models.MasteryView) if m.learner_id == learner.learner_id]
        reviews = [r for r in self.repo.list(models.Review) if r.learner_id == learner.learner_id]
        events = self.store.list_events(learner.learner_id)

        all_exercises = {ex.exercise_version_id: ex for ex in self.repo.list(models.ExerciseVersion)}
        export_obj = export_portfolio_evidence(
            learner,
            project=project,
            masteries=masteries,
            attempts=attempts,
            runs=runs,
            grades=grades,
            decisions=decisions,
            reviews=reviews,
            events=events,
            exercises=all_exercises,
            redact_secrets=redact_secrets,
            include_unverified=include_unverified,
        )
        if edited_markdown is not None:
            export_obj = export_obj.with_edits(markdown=edited_markdown, redact_secrets=redact_secrets)
        return export_obj.model_dump(mode="json")

    def run_ml_lab(self, seed: int = 42) -> dict[str, Any]:
        return run_ml_learning_lab(seed=seed).model_dump(mode="json")

    # ------------------------------------------------------------------
    # Backup, Restore, Deletion, Settings
    # ------------------------------------------------------------------

    def backup_data(self, dest_path: Path | str) -> dict[str, Any]:
        written = self.store.backup(Path(dest_path))
        return {"backup_path": str(written), "size_bytes": written.stat().st_size}

    def restore_data(self, backup_path: Path | str) -> dict[str, Any]:
        restored = EvidenceStore.restore(Path(backup_path), self.db.db_path)
        self.db.migrate()
        learner = self.get_active_learner()
        return {
            "restored_db_path": str(restored),
            "learner_id": learner.learner_id if learner else None,
        }

    # ------------------------------------------------------------------
    # Dashboard Read Feeds (Activity, Sessions, Agent Status)
    # ------------------------------------------------------------------

    @staticmethod
    def _summarize_activity_event(
        event: models.LearningEvent,
        *,
        skill_id: str | None,
        evidence_source: str | None,
    ) -> str:
        etype = event.event_type
        payload = event.payload
        target = skill_id or payload.get("project_id") or ""
        if etype == EventType.GRADE_ACCEPTED.value:
            grade = payload.get("grade") if isinstance(payload.get("grade"), Mapping) else {}
            res = grade.get("result", "graded")
            src = f" ({evidence_source})" if evidence_source else ""
            return f"Grade {res} on {target}{src}".strip()
        if etype == EventType.RUN_COMPLETED.value:
            outcome = payload.get("outcome", "completed")
            passed = payload.get("passed_tests", 0)
            total = payload.get("total_tests", 0)
            return f"Run {outcome} on {target} ({passed}/{total} tests)".strip()
        if etype == EventType.SKILL_AUTHORED.value:
            action = payload.get("action", "authored")
            return f"Skill {action}: {target} (v{payload.get('version', 1)})"
        if etype == EventType.PREREQUISITE_UPDATED.value:
            action = payload.get("action", "updated")
            return f"Prerequisite {action}: {payload.get('prerequisite_id')} -> {target}"
        if etype == EventType.EXERCISE_AUTHORED.value:
            return f"Exercise authored: {payload.get('exercise_version_id')} for {target}"
        if etype == EventType.OBJECTIVES_UPDATED.value:
            return f"Updated {payload.get('count', 0)} learning objective(s) ({payload.get('scope', 'learner')})"
        if etype == EventType.HINT_REVEALED.value:
            return f"Hint {payload.get('level', '')} revealed on {target}".strip()
        if etype == EventType.ATTEMPT_STARTED.value:
            return f"Started {payload.get('mode', '')} attempt on {target}".strip()
        if etype == EventType.ATTEMPT_SUBMITTED.value:
            return f"Submitted attempt on {target}".strip()
        if etype == EventType.REVIEW_SCHEDULED.value:
            return f"Scheduled review for {target} on {payload.get('due_local_date', '')}".strip()
        if etype == EventType.REVIEW_COMPLETED.value:
            return f"Completed review for {target}".strip()
        if etype == EventType.DECISION_RECORDED.value:
            return f"Recorded architecture decision ({payload.get('decision_id', '')})".strip()
        if etype == EventType.SNAPSHOT_IMPORTED.value:
            return f"Imported project snapshot ({payload.get('file_count', 0)} files)"
        if etype == EventType.CONTENT_PURGED.value:
            return f"Purged {payload.get('deleted_skills', 0)} preloaded skill(s) and {payload.get('deleted_exercises', 0)} exercise(s)"
        return f"{etype} {target}".strip()

    def list_activity(
        self,
        *,
        limit: int = 50,
        before: str | int | None = None,
        since: int | None = None,
        event_type: str | None = None,
        skill_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a paged, newest-first learning-event feed for the dashboard and agents."""
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200.")

        learner = self.get_active_learner()
        if learner is None:
            return {"items": [], "next_before": None, "has_more": False}

        before_seq: int | None = None
        before_ts: str | None = None
        if before is not None and str(before).strip():
            raw_before = str(before).strip()
            if raw_before.isdigit():
                before_seq = int(raw_before)
            else:
                before_ts = raw_before

        attempts_by_id = {
            a.attempt_id: a for a in self.repo.list(models.Attempt) if a.learner_id == learner.learner_id
        }
        all_events = self.store.list_events(learner.learner_id, event_type=event_type)
        # Newest first by sequence (descending).
        all_events.sort(key=lambda e: (e.sequence or 0, e.occurred_at, e.event_id), reverse=True)

        matched: list[dict[str, Any]] = []
        for ev in all_events:
            seq = ev.sequence or 0
            if before_seq is not None and seq >= before_seq:
                continue
            if before_ts is not None and ev.occurred_at >= before_ts:
                continue
            if since is not None and seq <= since:
                continue

            payload = ev.payload
            attempt_id = payload.get("attempt_id") if isinstance(payload.get("attempt_id"), str) else None
            attempt = attempts_by_id.get(attempt_id) if attempt_id else None

            ev_skill = payload.get("skill_id") if isinstance(payload.get("skill_id"), str) else (
                attempt.skill_id if attempt else None
            )
            if skill_id is not None and ev_skill != skill_id:
                continue

            ev_session = payload.get("session_id") if isinstance(payload.get("session_id"), str) else (
                attempt.session_id if attempt else None
            )
            ev_agent = payload.get("agent_client") if isinstance(payload.get("agent_client"), str) else None
            ev_source: str | None = None
            if ev.event_type == EventType.GRADE_ACCEPTED.value and isinstance(payload.get("grade"), Mapping):
                raw_src = payload["grade"].get("evidence_source")
                ev_source = str(raw_src) if raw_src else None
            elif ev.event_type == EventType.RUN_COMPLETED.value and payload.get("verification_kind"):
                ev_source = str(payload["verification_kind"])

            matched.append(
                {
                    "event_id": ev.event_id,
                    "sequence": ev.sequence,
                    "type": ev.event_type,
                    "skill": ev_skill,
                    "session": ev_session,
                    "agent_client": ev_agent,
                    "evidence_source": ev_source,
                    "test_author": payload.get("test_author"),
                    "timestamp": ev.occurred_at,
                    "summary": self._summarize_activity_event(ev, skill_id=ev_skill, evidence_source=ev_source),
                    "payload": payload,
                }
            )
            if len(matched) > limit:
                break

        has_more = len(matched) > limit
        page = matched[:limit]
        next_before = page[-1]["sequence"] if (has_more and page) else None
        return {
            "items": page,
            "next_before": next_before,
            "has_more": has_more,
        }

    def list_sessions(
        self,
        *,
        limit: int = 50,
        before: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a paged, newest-first session list for learning history."""
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200.")

        learner = self.get_active_learner()
        if learner is None:
            return {"sessions": [], "next_before": None, "has_more": False}

        projects_by_id = {p.project_id: p for p in self.repo.list(models.Project)}
        attempts_per_session: dict[str, int] = {}
        for att in self.repo.list(models.Attempt):
            if att.session_id:
                attempts_per_session[att.session_id] = attempts_per_session.get(att.session_id, 0) + 1

        sessions = [
            s
            for s in self.repo.list(models.Session)
            if s.learner_id == learner.learner_id and (project_id is None or s.project_id == project_id)
        ]
        sessions.sort(key=lambda s: (s.started_at, s.session_id), reverse=True)

        before_cursor: tuple[str, str] | None = None
        if before is not None and before.strip():
            raw = before.strip()
            if "|" in raw:
                ts_part, sid_part = raw.split("|", 1)
                before_cursor = (ts_part, sid_part)
            else:
                before_cursor = (raw, "")

        filtered: list[models.Session] = []
        for sess in sessions:
            if before_cursor is not None:
                if before_cursor[1]:
                    if (sess.started_at, sess.session_id) >= before_cursor:
                        continue
                else:
                    if sess.started_at >= before_cursor[0]:
                        continue
            filtered.append(sess)
            if len(filtered) > limit:
                break

        has_more = len(filtered) > limit
        page = filtered[:limit]
        items: list[dict[str, Any]] = []
        for sess in page:
            proj = projects_by_id.get(sess.project_id) if sess.project_id else None
            items.append(
                {
                    "id": sess.session_id,
                    "session_id": sess.session_id,
                    "project": sess.project_id,
                    "project_id": sess.project_id,
                    "project_alias": proj.root_alias if proj else None,
                    "stage": sess.stage.value,
                    "state": sess.state.value,
                    "budget_minutes": sess.budget_minutes,
                    "started": sess.started_at,
                    "started_at": sess.started_at,
                    "updated_at": sess.updated_at,
                    "completed": sess.completed_at,
                    "completed_at": sess.completed_at,
                    "agent_client": sess.agent_client,
                    "context_summary": sess.context_summary,
                    "objectives_count": len(sess.learning_objectives) or len(sess.task_plan),
                    "attempts_count": attempts_per_session.get(sess.session_id, 0),
                }
            )
        next_before = f"{page[-1].started_at}|{page[-1].session_id}" if (has_more and page) else None
        return {
            "sessions": items,
            "next_before": next_before,
            "has_more": has_more,
        }

    def get_agent_status(self) -> dict[str, Any]:
        """Return the last recorded external agent client and its last activity timestamp."""
        latest_agent: str | None = None
        latest_ts: str | None = None

        def _consider(agent: str | None, ts: str | None) -> None:
            nonlocal latest_agent, latest_ts
            if not agent or not ts:
                return
            if latest_ts is None or ts > latest_ts:
                latest_agent = agent
                latest_ts = ts

        for sess in self.repo.list(models.Session):
            _consider(sess.agent_client, sess.updated_at or sess.started_at)
        for skill in self.repo.list(models.Skill):
            _consider(skill.author, skill.updated_at or skill.created_at)
        for ex in self.repo.list(models.ExerciseVersion):
            _consider(ex.author, ex.created_at)
        for ev in self.store.list_events():
            agent = ev.payload.get("agent_client")
            if isinstance(agent, str):
                _consider(agent, ev.occurred_at)

        active = False
        if latest_ts is not None:
            try:
                parsed_ts = datetime.fromisoformat(latest_ts)
                if parsed_ts.tzinfo is None:
                    parsed_ts = parsed_ts.replace(tzinfo=UTC)
                active = (datetime.now(UTC) - parsed_ts.astimezone(UTC)) <= timedelta(minutes=5)
            except ValueError:
                active = False

        return {
            "agent_client": latest_agent,
            "last_activity_at": latest_ts,
            "active": active,
        }

    def delete_data(
        self,
        *,
        project_id: str | None = None,
        skill_id: str | None = None,
        delete_learner: bool = False,
        confirm: bool = False,
    ) -> dict[str, Any]:
        if not confirm:
            raise ValidationError("Explicit confirmation (confirm=True) is required for destructive data deletion.")
        if project_id is None and skill_id is None and not delete_learner:
            raise ValidationError("Specify at least one deletion scope: project_id, skill_id, or delete_learner=True.")

        learner = self.get_active_learner()
        if learner is None:
            raise NotFoundError("No active learner found to delete data for.")

        if delete_learner:
            for proj in self.repo.list(models.Project):
                self.store.delete_scope(learner.learner_id, project_id=proj.project_id, reducer_fn=None)
                self.repo.delete(models.Project, proj.project_id)
            counts = self.store.delete_scope(learner.learner_id)
            return {"scope": "learner", "deleted": counts}

        if project_id is not None and self.repo.get(models.Project, project_id) is None:
            raise NotFoundError(f"Unknown project '{project_id}'.")
        if skill_id is not None and skill_id not in self.curriculum.skills:
            raise NotFoundError(f"Unknown skill '{skill_id}'.")

        counts = self.store.delete_scope(
            learner.learner_id,
            project_id=project_id,
            skill_id=skill_id,
            reducer_fn=self._build_replay_reducer(),
        )
        if project_id is not None and skill_id is None:
            self.repo.delete(models.Project, project_id)

        scope_name = (
            "project_skill" if (project_id and skill_id) else ("project" if project_id else "skill")
        )
        return {
            "scope": scope_name,
            "project_id": project_id,
            "skill_id": skill_id,
            "deleted": counts,
        }

    def get_settings(self) -> dict[str, Any]:
        learner = self.get_active_learner()
        return {
            "config": self.config.model_dump(mode="json"),
            "policy_version": self.config.policy_version(),
            "learner": learner.model_dump(mode="json") if learner else None,
        }

    def update_settings(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        _check_no_embedded_secrets(dict(patch))
        merged = _deep_merge(self.config.model_dump(mode="json"), patch)
        _check_no_embedded_secrets(merged)
        try:
            new_cfg = ForgeConfig.model_validate(merged)
        except Exception as exc:
            raise ValidationError(f"Invalid configuration update: {exc}") from exc

        old_policy = self.config.policy_version()
        save_config(new_cfg, forge_home=self.forge_home)
        self.config = new_cfg
        self.scheduler = Scheduler(self.config)
        self._isolation_ready_cache = None

        learner = self.get_active_learner()
        if learner is not None:
            updated_learner = learner.model_copy(
                update={
                    "timezone": new_cfg.learner.timezone,
                    "locale": new_cfg.learner.locale,
                    "explanation_locale": new_cfg.learner.explanation_locale,
                    "goals": list(new_cfg.learner.goals),
                    "preferences": {
                        **learner.preferences,
                        "daily_minutes": new_cfg.learner.daily_minutes,
                    },
                }
            )
            self.repo.upsert(updated_learner)
            if new_cfg.policy_version() != old_policy:
                self._replay_learner(updated_learner.learner_id)

        return self.get_settings()
