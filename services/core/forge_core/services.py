"""Unified application service wiring FORGE domain, storage, learning, tutoring, runner, and export."""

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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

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
    ExerciseKind,
    HintLevel,
    MasteryLabel,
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
    ProviderError,
    StateTransitionError,
    ValidationError,
)
from forge_core.export.portfolio import export_portfolio_evidence
from forge_core.learning.assistance import request_hint as apply_hint_request
from forge_core.learning.bkt import is_bkt_eligible
from forge_core.learning.evaluation import evaluate_learning_effectiveness
from forge_core.learning.graph import CurriculumExercise, CurriculumGraph, load_curriculum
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
from forge_core.retrieval.source_index import RetrievedChunk, SourceIndex
from forge_core.runner.controller import TrustedTestController, resolve_trusted_template
from forge_core.runner.isolation import check_isolation
from forge_core.runner.postgres_runner import PostgresRLSRunner
from forge_core.storage.db import Database
from forge_core.storage.evidence_store import EvidenceStore, ReplayReducer
from forge_core.storage.repositories import ForgeRepository, _upsert
from forge_core.tutoring.provider import ModelProvider, ProviderGateway, build_provider_from_config
from forge_core.tutoring.roles import Assessor, CurriculumPlanner, Tutor, TutorContext

DEFAULT_LEARNER_ID = "learner-default"

CALIBRATION_DISCLAIMER = (
    "BKT mastery estimate p and the 0.85 policy threshold are heuristic local indicators, "
    "not scientifically calibrated probabilities of real-world competency."
)


AGENT_CLIENT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
MAX_CONTEXT_SUMMARY_CHARS = 4000
MAX_PROPOSAL_TEXT_CHARS = 8000
MAX_PROPOSAL_CRITERIA = 50
MAX_EXERCISE_PROMPT_CHARS = 8000

_SUBMITTED_STATES = (AttemptState.GRADED, AttemptState.EVALUATION_FAILED)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def validate_agent_client(agent_client: str | None) -> str | None:
    """Parse the external agent's self-reported client slug (e.g. 'claude-code')."""
    if agent_client is None:
        return None
    if not isinstance(agent_client, str) or not AGENT_CLIENT_PATTERN.fullmatch(agent_client):
        raise ValidationError(
            "agent_client must be a short lowercase slug (letters, digits, '.', '_', '-'; max 40)."
        )
    return agent_client


def _agent_tag(agent_client: str | None) -> dict[str, str]:
    return {"agent_client": agent_client} if agent_client else {}


def _bounded_text(value: str, *, field: str, limit: int, required: bool = False) -> str:
    text = value.strip()
    if required and not text:
        raise ValidationError(f"{field} is required.")
    if len(text) > limit:
        raise ValidationError(f"{field} exceeds {limit} characters.")
    return text


def _deep_merge(base: dict[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _build_pack_exercise_dirs(packs_root: Path) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    if not packs_root.is_dir():
        return mapping
    for pack_yaml in sorted(packs_root.rglob("pack.yaml")):
        raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8")) or {}
        for ex in raw.get("exercises", []):
            mapping[f"{ex['exercise_id']}@{ex['version']}"] = pack_yaml.parent
    return mapping


def _public_exercise_dict(ex: models.ExerciseVersion) -> dict[str, Any]:
    data = ex.model_dump(
        mode="json",
        exclude={"solution_ref", "negative_solution_ref", "protected_tests"},
    )
    if isinstance(ex, CurriculumExercise):
        data["file_allowlist"] = list(ex.file_allowlist)
        data["public_tests"] = list(ex.public_tests)
        data["protected_tests_count"] = len(ex.protected_tests)
        data["is_executable"] = resolve_trusted_template(ex) != "manual"
    else:
        data["file_allowlist"] = ["response.md"]
        data["public_tests"] = []
        data["protected_tests_count"] = 0
        data["is_executable"] = False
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
        providers: Mapping[str, ModelProvider] | None = None,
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

        self.packs_root = self.repo_root / "content" / "packs"
        self.curriculum: CurriculumGraph = load_curriculum(self.packs_root)
        self.exercise_pack_dirs: dict[str, Path] = _build_pack_exercise_dirs(self.packs_root)
        self._sync_curriculum()

        self.scheduler = Scheduler(self.config)
        self.postgres_runner = PostgresRLSRunner()
        self.controller = TrustedTestController(
            fixtures_dir=self.repo_root / "content" / "fixtures",
            postgres_runner=self.postgres_runner,
        )

        self._provider_override = dict(providers) if providers is not None else None
        self.gateway = self._build_gateway()
        self.tutor = Tutor(self.gateway)
        self.planner = CurriculumPlanner(self.gateway)
        self.assessor = Assessor(self.gateway)
        self._isolation_ready_cache = None

        self._runs_lock = threading.Lock()
        self._active_cancel_events: dict[str, threading.Event] = {}
        self._isolation_ready_cache: bool | None = None

    def get_isolation_ready(self, *, refresh: bool = False) -> bool:
        """Return cached isolated container availability without slowing health polls."""
        if self._isolation_ready_cache is None or refresh:
            iso = check_isolation(self.config.runner)
            self._isolation_ready_cache = bool(iso.available and all(iso.images_ready.values()))
        return self._isolation_ready_cache

    def _build_gateway(self) -> ProviderGateway:
        if self._provider_override is not None:
            return ProviderGateway(self.config, providers=self._provider_override, call_recorder=self.repo)
        built: dict[str, ModelProvider] = {}
        pcfg = self.config.providers
        if pcfg.active and pcfg.active in pcfg.configs:
            endpoint = pcfg.configs[pcfg.active]
            if endpoint.kind == "fake" or (pcfg.consent_granted and pcfg.active in pcfg.allowed):
                built[pcfg.active] = build_provider_from_config(pcfg.active, endpoint)
        return ProviderGateway(self.config, providers=built, call_recorder=self.repo)

    def _sync_curriculum(self) -> None:
        with self.db.transaction() as conn:
            for skill_id in self.curriculum.topological_order:
                skill = self.curriculum.skills[skill_id]
                _upsert(
                    conn,
                    models.Skill(
                        skill_id=skill.skill_id,
                        pack_id=skill.pack_id,
                        title=skill.title,
                        description=skill.description,
                        track=skill.track,
                        current_version=skill.current_version,
                        is_practical=skill.is_practical,
                    ),
                )
            for sv in self.curriculum.skill_versions.values():
                _upsert(conn, sv)
            for ex in self.curriculum.exercises.values():
                _upsert(
                    conn,
                    models.ExerciseVersion(
                        exercise_version_id=ex.exercise_version_id,
                        exercise_id=ex.exercise_id,
                        skill_id=ex.skill_id,
                        skill_version=ex.skill_version,
                        version=ex.version,
                        kind=ex.kind,
                        difficulty=ex.difficulty,
                        expected_minutes=ex.expected_minutes,
                        runner=ex.runner,
                        verification_kind=ex.verification_kind,
                        simulation_label=ex.simulation_label,
                        prompt=ex.prompt,
                        prompt_vi=ex.prompt_vi,
                        starter_code=ex.starter_code,
                        hints=ex.hints,
                        rubric=ex.rubric,
                        fixture_hash=ex.fixture_hash,
                        test_hash=ex.test_hash,
                        rubric_hash=ex.rubric_hash,
                        solution_ref=ex.solution_ref,
                        quarantine_status=ex.quarantine_status,
                        is_diagnostic=ex.is_diagnostic,
                        is_transfer=ex.is_transfer,
                        is_recall=ex.is_recall,
                    ),
                )
            existing_hashes = {
                row["source_id"]: row["content_hash"]
                for row in conn.execute("SELECT source_id, content_hash FROM sources WHERE project_id IS NULL")
            }

        stale_or_new = [
            src
            for src in self.curriculum.sources.values()
            if existing_hashes.get(src.source_id) != src.content_hash
        ]
        if stale_or_new:
            self.source_index.index_sources(stale_or_new, project_id=None, scope="pack_doc")

    def _build_replay_reducer(self) -> ReplayReducer:
        all_exercises: dict[str, models.ExerciseVersion] = dict(self.curriculum.exercises)
        for ex in self.repo.list(models.ExerciseVersion):
            all_exercises.setdefault(ex.exercise_version_id, ex)
        skills = self.curriculum.skills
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
        ex = self.curriculum.exercises.get(exercise_version_id)
        if ex is not None:
            return ex
        stored = self.repo.get(models.ExerciseVersion, exercise_version_id)
        if stored is None:
            raise NotFoundError(f"Unknown exercise version '{exercise_version_id}'.")
        return stored

    def _read_solution_text(self, exercise: models.ExerciseVersion) -> str | None:
        if not exercise.solution_ref:
            return None
        pack_dir = self.exercise_pack_dirs.get(exercise.exercise_version_id)
        if pack_dir is None:
            return None
        candidate = (pack_dir / exercise.solution_ref).resolve()
        if not candidate.is_relative_to(pack_dir.resolve()) or not candidate.is_file():
            return None
        return candidate.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Workspace & Diagnostics
    # ------------------------------------------------------------------

    def init_workspace(self) -> dict[str, Any]:
        cfg_path = default_config_path(self.forge_home)
        if not cfg_path.exists():
            save_config(self.config, cfg_path)
        self.db.migrate()
        self._sync_curriculum()
        learner = self.ensure_learner()
        return {
            "forge_home": str(self.forge_home),
            "config_path": str(cfg_path),
            "db_path": str(self.db.db_path),
            "learner": learner.model_dump(mode="json"),
            "skills_count": len(self.curriculum.skills),
            "exercises_count": len(self.curriculum.exercises),
            "sources_count": len(self.curriculum.sources),
            "offline": not self.gateway.has_active_provider(),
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

        pcfg = self.config.providers
        active_ep = pcfg.configs.get(pcfg.active) if pcfg.active else None
        api_key_env = active_ep.api_key_env if active_ep else None
        api_key_present = bool(os.environ.get(api_key_env)) if api_key_env else None
        provider_online = self.gateway.has_active_provider() and (api_key_present is not False)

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
        if not provider_online:
            unavailable.append("remote_inference_offline")
            if pcfg.active and active_ep and api_key_env and not api_key_present:
                remediation.append(f"Export {api_key_env} in your shell environment to enable '{pcfg.active}'.")
            elif pcfg.active and not pcfg.consent_granted:
                remediation.append("Grant provider consent (providers.consent_granted=true) in settings to enable inference.")
            else:
                remediation.append("Offline mode active: deterministic learning, labs, and review work without an LLM.")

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
            "provider": {
                "active": pcfg.active,
                "offline": not self.gateway.has_active_provider(),
                "consent_granted": pcfg.consent_granted,
                "allowed": list(pcfg.allowed),
                "endpoint_kind": active_ep.kind if active_ep else None,
                "model": active_ep.model if active_ep else None,
                "api_key_env": api_key_env,
                "api_key_present": api_key_present,
            },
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

        plan = self.scheduler.plan(
            self.curriculum.skills,
            mastery_views,
            reviews,
            self.curriculum.exercises,
            project_skills=project_weights,
            misconceptions=misconceptions,
            skill_versions=self.curriculum.skill_versions,
            budget_minutes=minutes,
            now_utc=now_utc,
            timezone=tz,
            allow_override_blocked=override_blocked,
        )

        enriched_tasks: list[dict[str, Any]] = []
        for task in plan.tasks:
            skill = self.curriculum.skills.get(task.skill_id)
            ex = self.curriculum.exercises.get(task.exercise_version_id)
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
                skill = self.curriculum.skills.get(sid)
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
                recent_independent.append(
                    {
                        "attempt_id": att.attempt_id,
                        "skill_id": att.skill_id,
                        "exercise_version_id": att.exercise_version_id,
                        "submitted_at": att.submitted_at or att.updated_at,
                        "verification_kind": (
                            latest_run.verification_kind.value
                            if latest_run
                            else self._resolve_exercise(att.exercise_version_id).verification_kind.value
                        ),
                        "simulation_label": latest_run.simulation_label if latest_run else None,
                    }
                )
            if len(recent_independent) >= 10:
                break

        demonstrated_count = 0
        practicing_count = 0
        review_due_count = 0
        assessed_count = 0
        skills_needing_practice: list[dict[str, Any]] = []
        for sid in self.curriculum.topological_order:
            skill = self.curriculum.skills[sid]
            view = mastery_views.get(sid)
            rev = reviews.get(sid)
            label = effective_display_label(view, rev, today_local, timezone=tz)
            if view is not None and view.evidence_ids:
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
                        "p": view.p if view is not None else None,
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
        total_skills = len(self.curriculum.skills)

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

        offline = not self.gateway.has_active_provider()
        return {
            "available_minutes": minutes,
            "timezone": tz,
            "today_local": today_local.isoformat(),
            "offline": offline,
            "provider_status": {
                "offline": offline,
                "active": self.config.providers.active,
                "consent_granted": self.config.providers.consent_granted,
            },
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
            "project_completion": {
                "project_id": current_project.project_id if current_project else None,
                "mapped_skills": len(project_skill_rows),
                "approved_skills": len(approved_ps),
                "demonstrated_mapped_skills": completed_project_skills,
                "decisions_recorded": decisions_count,
                "fraction": round(completed_project_skills / len(approved_ps), 4) if approved_ps else 0.0,
            },
            "learning_progress": {
                "total_skills": total_skills,
                "assessed_skills": assessed_count,
                "practicing_skills": practicing_count,
                "review_due_skills": review_due_count,
                "demonstrated_skills": demonstrated_count,
                "fraction": round(demonstrated_count / total_skills, 4) if total_skills else 0.0,
            },
            "active_sessions": active_sessions,
            "active_attempts": active_attempts,
            "calibration_disclaimer": CALIBRATION_DISCLAIMER,
        }

    def list_skills(self, track: str | None = None, q: str | None = None) -> dict[str, Any]:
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

        for sid in self.curriculum.topological_order:
            skill = self.curriculum.skills[sid]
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
                    "current_version": skill.current_version,
                    "is_practical": skill.is_practical,
                    "prerequisite_ids": list(skill.prerequisite_ids),
                    "display_label": label.value,
                    "policy_state": view.policy_state.value if view else MasteryLabel.UNASSESSED.value,
                    "p": view.p if observed else None,
                    "evidence_count": len(view.evidence_ids) if view else 0,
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
        skill = self.curriculum.skills.get(skill_id)
        if skill is None:
            raise NotFoundError(f"Unknown skill '{skill_id}'.")
        sv = self.curriculum.skill_versions[f"{skill_id}@{skill.current_version}"]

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
            p_skill = self.curriculum.skills.get(prereq_id)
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
            s.skill_id for s in self.curriculum.skills.values() if skill_id in s.prerequisite_ids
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
            for ex in self.curriculum.exercises.values()
            if ex.skill_id == skill_id
        ]
        sources = [
            self.curriculum.sources[origin].model_dump(mode="json", exclude={"content"})
            for origin in sv.sources
            if origin in self.curriculum.sources
        ]

        return {
            "skill": skill.model_dump(mode="json"),
            "skill_version": sv.model_dump(mode="json"),
            "display_label": display_label.value,
            "policy_state": view.policy_state.value if view else MasteryLabel.UNASSESSED.value,
            "p": view.p if observed else None,
            "p_before_last": view.p_before_last if observed else None,
            "last_explanation": view.last_explanation if view else "Unassessed: no eligible independent evidence yet.",
            "calibration_disclaimer": CALIBRATION_DISCLAIMER,
            "evidence_count": len(view.evidence_ids) if view else 0,
            "evidence_types": evidence_types,
            "independent_pass_count": view.independent_pass_count if view else 0,
            "distinct_passed_exercises": list(view.distinct_passed_exercises) if view else [],
            "practical_verified": view.practical_verified if view else False,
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
            planner=self.planner,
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
        learner = self.ensure_learner()
        bundle = import_project_snapshot(Path(path), root_alias=alias, config=self.config)
        return self._persist_snapshot_bundle(
            bundle, learner=learner, ticket_text=ticket_text, agent_client=agent_client
        )

    def refresh_project(
        self, project_id: str, ticket_text: str | None = None, agent_client: str | None = None
    ) -> dict[str, Any]:
        agent_client = validate_agent_client(agent_client)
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
            bundle, learner=learner, ticket_text=ticket_text, agent_client=agent_client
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

        return {
            "project": project.model_dump(mode="json"),
            "snapshot": snapshot.model_dump(mode="json") if snapshot else None,
            "stale": stale,
            "files": files,
            "project_skills": [
                {
                    **ps.model_dump(mode="json"),
                    "skill_title": self.curriculum.skills[ps.skill_id].title
                    if ps.skill_id in self.curriculum.skills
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
        if not question.strip() or not chosen_option.strip() or not learner_rationale.strip():
            raise ValidationError("Decision question, chosen_option, and learner_rationale are required.")

        decision = models.Decision(
            decision_id=f"dec-{uuid.uuid4().hex[:12]}",
            learner_id=learner.learner_id,
            project_id=project_id,
            snapshot_id=project.latest_snapshot_id,
            ticket_id=ticket_id,
            question=question.strip(),
            chosen_option=chosen_option.strip(),
            alternatives=[a.strip() for a in (alternatives or []) if a.strip()],
            learner_rationale=learner_rationale.strip(),
            verification_links=[v.strip() for v in (verification_links or []) if v.strip()],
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
        transfer_ex = pkg.transfer_exercise
        skill_id = transfer_ex.skill_id
        if skill_id not in self.curriculum.skills and self.curriculum.topological_order:
            skill_id = self.curriculum.topological_order[0]
        if skill_id in self.curriculum.skills:
            skill_ver = self.curriculum.skills[skill_id].current_version
            transfer_ex = transfer_ex.model_copy(
                update={"skill_id": skill_id, "skill_version": skill_ver}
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

        if topic is not None:
            if topic not in self.curriculum.skills:
                raise NotFoundError(f"Unknown skill topic '{topic}'.")
            topic_skills = {topic: self.curriculum.skills[topic]}
            topic_exercises = {
                evid: ex for evid, ex in self.curriculum.exercises.items() if ex.skill_id == topic
            }
            plan = self.scheduler.plan(
                topic_skills,
                mastery_views,
                reviews,
                topic_exercises,
                skill_versions=self.curriculum.skill_versions,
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
                self.curriculum.skills,
                mastery_views,
                reviews,
                self.curriculum.exercises,
                project_skills=project_weights,
                skill_versions=self.curriculum.skill_versions,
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
        self.repo.upsert(session)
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
        submission_text: str,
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

            if self.gateway.has_active_provider():
                try:
                    chunks = self.source_index.search(exercise.skill_id, limit=3)
                    graded = self.assessor.grade(
                        attempt,
                        exercise,
                        exercise.rubric,
                        run_result,
                        chunks,
                        submission_text,
                        solution_text=self._read_solution_text(exercise),
                    )
                    return graded.model_copy(
                        update={
                            "supersedes_grade_id": supersedes_grade_id,
                            "evidence_source": run_result.verification_kind,
                        }
                    )
                except ProviderError as exc:
                    observed_facts.append(f"assessor_provider_fallback={exc.code}")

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

        # Qualitative exercise: judged by a model. FORGE never requires its own provider here;
        # without one, the grade waits for an external agent's provisional proposal.
        if not self.gateway.has_active_provider():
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
                observed_facts=[*observed_facts, "assessor=none"],
                supersedes_grade_id=supersedes_grade_id,
                created_at=now_iso,
            )
        chunks = self.source_index.search(exercise.skill_id, limit=4)
        try:
            graded = self.assessor.grade(
                attempt,
                exercise,
                exercise.rubric,
                None,
                chunks,
                submission_text,
                solution_text=self._read_solution_text(exercise),
            )
            return graded.model_copy(update={"supersedes_grade_id": supersedes_grade_id})
        except ProviderError as exc:
            observed_facts.append(f"assessor_provider_error={exc.code}")
            return models.Grade(
                grade_id=grade_id,
                attempt_id=attempt.attempt_id,
                rubric_version=rubric_version,
                evidence=[],
                result="pending",
                correct=None,
                uncertainty="high",
                disagreement_flag=False,
                provisional=True,
                feedback=f"Qualitative assessment pending due to provider error: {exc.message}",
                observed_facts=observed_facts,
                supersedes_grade_id=supersedes_grade_id,
                created_at=now_iso,
            )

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

        now_iso = _now_iso()
        entry_file = (
            exercise.file_allowlist[0]
            if isinstance(exercise, CurriculumExercise) and exercise.file_allowlist
            else "response.md"
        )
        if submission_files is not None:
            files_map = dict(submission_files)
            raw_text = files_map.get(entry_file) or next(iter(files_map.values()), "")
        else:
            raw_text = (
                submission_content
                if submission_content is not None
                else (attempt.submission_content if attempt.submission_content is not None else attempt.draft_content)
            )
            files_map = {entry_file: raw_text}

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
        elif attempt.state in (AttemptState.SUBMITTED, AttemptState.EVALUATION_FAILED):
            raw_text = attempt.submission_content or ""
            files_map = {entry_file: raw_text}
        else:
            raise StateTransitionError(
                f"Attempt '{attempt_id}' in state '{attempt.state.value}' cannot be submitted."
            )

        eval_state = transition_attempt_state(attempt.state, AttemptState.EVALUATING)
        attempt = attempt.model_copy(update={"state": eval_state, "updated_at": _now_iso()})
        self.repo.upsert(attempt)

        is_executable = (
            isinstance(exercise, CurriculumExercise) and resolve_trusted_template(exercise) != "manual"
        )
        run_obj: models.Run | None = None
        if is_executable:
            assert isinstance(exercise, CurriculumExercise)
            cancel_event = threading.Event()
            with self._runs_lock:
                self._active_cancel_events[attempt_id] = cancel_event
            try:
                ws = self.controller.prepare(exercise, files_map)
                pack_dir = self.exercise_pack_dirs.get(exercise.exercise_version_id)
                try:
                    run_obj = self.controller.run(
                        ws,
                        exercise,
                        attempt_id=attempt_id,
                        config=self.config.runner,
                        cancel_event=cancel_event,
                        pack_dir=pack_dir,
                    )
                except ExecutionUnavailableError:
                    if not allow_manual_fallback:
                        failed_state = transition_attempt_state(attempt.state, AttemptState.EVALUATION_FAILED)
                        attempt = attempt.model_copy(update={"state": failed_state, "updated_at": _now_iso()})
                        self.repo.upsert(attempt)
                        raise
                    run_obj = self.controller.record_manual_fallback(
                        exercise,
                        attempt_id=attempt_id,
                        reason="Isolation runtime unavailable; recorded as manual unverified fallback.",
                    )
            finally:
                with self._runs_lock:
                    self._active_cancel_events.pop(attempt_id, None)

            self.repo.upsert(run_obj)
            self.store.append(
                DomainEvent(
                    event_type=EventType.RUN_COMPLETED,
                    learner_id=attempt.learner_id,
                    payload={
                        "run_id": run_obj.run_id,
                        "attempt_id": attempt_id,
                        "skill_id": attempt.skill_id,
                        "outcome": run_obj.outcome.value,
                        "verification_kind": run_obj.verification_kind.value,
                        "passed_tests": run_obj.passed_tests,
                        "total_tests": run_obj.total_tests,
                    },
                    occurred_at=run_obj.created_at,
                    idempotency_key=f"run-completed:{run_obj.run_id}",
                )
            )

        grade = self._grade_submission(
            attempt=attempt,
            exercise=exercise,
            run_result=run_obj,
            submission_text=raw_text,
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
                    "skill_id": attempt.skill_id,
                    "grade": grade.model_dump(mode="json"),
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
                submission_text=attempt.submission_content or "",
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
    # Tutor, Retrieval, Reviews, Interviews, Evidence, ML Lab
    # ------------------------------------------------------------------

    def ask_tutor(
        self,
        *,
        attempt_id: str | None = None,
        question: str = "",
        skill_id: str | None = None,
        mode: str | AssistanceMode | None = None,
        session_id: str | None = None,
        hint_level: str | HintLevel = HintLevel.H0,
    ) -> dict[str, Any]:
        learner = self.ensure_learner()
        attempt: models.Attempt | None = None
        exercise: models.ExerciseVersion | None = None
        project_id: str | None = None

        if attempt_id is not None:
            attempt = self.repo.get(models.Attempt, attempt_id)
            if attempt is None:
                raise NotFoundError(f"Unknown attempt '{attempt_id}'.")
            exercise = self._resolve_exercise(attempt.exercise_version_id)
            skill_id = attempt.skill_id
            session_id = session_id or attempt.session_id
            effective_mode = (
                AssistanceMode.PRACTICE
                if (attempt.mode == AssistanceMode.INDEPENDENT and attempt.is_assisted)
                else attempt.mode
            )
            effective_hint = attempt.highest_hint_level
        else:
            effective_mode = (
                mode
                if isinstance(mode, AssistanceMode)
                else (AssistanceMode(mode) if mode else AssistanceMode.TUTOR)
            )
            effective_hint = hint_level if isinstance(hint_level, HintLevel) else HintLevel(hint_level)

        if session_id is not None:
            sess = self.repo.get(models.Session, session_id)
            if sess is not None:
                project_id = sess.project_id

        search_terms = [question.strip()]
        if skill_id and skill_id in self.curriculum.skills:
            sk = self.curriculum.skills[skill_id]
            search_terms.append(f"{sk.title} {sk.description}")
        query = " ".join(t for t in search_terms if t).strip()
        chunks: list[RetrievedChunk] = (
            self.source_index.search(query, project_id=project_id, limit=5) if query else []
        )
        if not chunks and skill_id:
            chunks = self.source_index.search(skill_id, limit=5)

        solution_text = (
            self._read_solution_text(exercise)
            if exercise is not None and effective_mode != AssistanceMode.INDEPENDENT
            else None
        )
        ctx = TutorContext(
            learner_question=question,
            exercise=exercise,
            hint_level=effective_hint,
            retrieved_chunks=chunks,
            solution_text=solution_text,
            explanation_locale=learner.explanation_locale,
            learner_id=learner.learner_id,
            session_id=session_id,
        )
        action = self.tutor.next(ctx, mode=effective_mode)
        return action.model_dump(mode="json")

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

        due: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        for rev in sorted(reviews, key=lambda r: (r.due_local_date, r.skill_id)):
            skill = self.curriculum.skills.get(rev.skill_id)
            recall_ex = next(
                (
                    ex
                    for ex in self.curriculum.exercises.values()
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
        scenarios: list[dict[str, Any]] = []
        definitions = [
            ("architecture_walkthrough", "Architecture Walkthrough", "iv-diag-walkthrough@1"),
            ("design_tradeoffs", "Design Trade-Offs", "iv-tradeoff-rls-vs-app@1"),
            ("security_review", "Security & Code Review", "iv-review-pr-boundary@1"),
            ("debugging", "Failure Modes & Debugging", "iv-debug-failure-repair@1"),
            ("unfamiliar_code_reading", "Post-Agent Diff & Transfer Verification", "iv-transfer-post-agent-bug@1"),
            ("fundamentals", "Fundamentals & Evidence Rigor", "iv-recall-evidence-claim@1"),
            ("live_coding", "Live Isolated Coding", "fund-transfer-complexity@1"),
        ]
        for scenario_id, label, default_ex_id in definitions:
            ex = self.curriculum.exercises.get(default_ex_id)
            if ex is None and self.curriculum.exercises:
                ex = next(iter(self.curriculum.exercises.values()))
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

        exercise_version_id: str | None = None
        if topic is not None:
            if topic not in self.curriculum.skills:
                raise NotFoundError(f"Unknown skill topic '{topic}'.")
            matching = [ex for ex in self.curriculum.exercises.values() if ex.skill_id == topic]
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
                    matching = [ex for ex in self.curriculum.exercises.values() if ex.skill_id == sid]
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
                "Independent interview mode: AI hints, tutor generation, and solution retrieval are disabled. "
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

        all_exercises: dict[str, models.ExerciseVersion] = dict(self.curriculum.exercises)
        for ex in self.repo.list(models.ExerciseVersion):
            all_exercises.setdefault(ex.exercise_version_id, ex)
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
        self._sync_curriculum()
        learner = self.get_active_learner()
        return {
            "restored_db_path": str(restored),
            "learner_id": learner.learner_id if learner else None,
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
            "offline": not self.gateway.has_active_provider(),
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
        self.gateway = self._build_gateway()
        self.tutor = Tutor(self.gateway)
        self.planner = CurriculumPlanner(self.gateway)
        self.assessor = Assessor(self.gateway)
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
