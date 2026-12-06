"""Typed access to the relational records and the source index."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from typing import TypeVar, get_args, get_origin

from pydantic import BaseModel

from forge_core.domain import models
from forge_core.errors import StateTransitionError
from forge_core.storage.db import Database

M = TypeVar("M", bound=BaseModel)

_TABLES: dict[type[BaseModel], tuple[str, tuple[str, ...]]] = {
    models.Learner: ("learners", ("learner_id",)),
    models.Skill: ("skills", ("skill_id",)),
    models.SkillPrerequisite: ("skill_prerequisites", ("skill_id", "prerequisite_id")),
    models.SkillVersion: ("skill_versions", ("skill_version_id",)),
    models.Project: ("projects", ("project_id",)),
    models.Snapshot: ("snapshots", ("snapshot_id",)),
    models.ProjectSkill: ("project_skills", ("project_skill_id",)),
    models.ExerciseVersion: ("exercise_versions", ("exercise_version_id",)),
    models.Session: ("sessions", ("session_id",)),
    models.Attempt: ("attempts", ("attempt_id",)),
    models.Run: ("runs", ("run_id",)),
    models.Grade: ("grades", ("grade_id",)),
    models.LearningEvent: ("learning_events", ("event_id",)),
    models.MasteryView: ("mastery_views", ("learner_id", "skill_id")),
    models.Review: ("reviews", ("learner_id", "skill_id")),
    models.Decision: ("decisions", ("decision_id",)),
    models.Source: ("sources", ("source_id",)),
}

_SUBMISSION_FIELDS = ("submission_content", "submission_files", "submission_hash", "mode")
_PRE_SUBMISSION_STATES = {models.AttemptState.CREATED, models.AttemptState.ACTIVE}
_FROZEN_EXERCISE_FIELDS = (
    "skill_id",
    "kind",
    "runner",
    "prompt",
    "fixture_hash",
    "test_hash",
    "rubric_hash",
    "file_allowlist",
    "entry_command_template",
    "starter_files",
    "public_tests",
    "protected_tests",
    "reference_solution",
)


def _expects_json_container(annotation: object) -> bool:
    if get_origin(annotation) in (list, dict):
        return True
    return any(get_origin(arg) in (list, dict) for arg in get_args(annotation))


def _record(model: type[M], row: sqlite3.Row) -> M:
    data = dict(row)
    for field, info in model.model_fields.items():
        if _expects_json_container(info.annotation) and isinstance(data.get(field), str):
            data[field] = json.loads(data[field])
    return model.model_validate(data)


def _upsert_row(
    conn: sqlite3.Connection, table: str, keys: tuple[str, ...], data: Mapping[str, object]
) -> None:
    # Identifiers come from the model registry and fixed column definitions.
    columns = ", ".join(data)
    placeholders = ", ".join("?" for _ in data)
    updates = ", ".join(f"{field} = excluded.{field}" for field in data if field not in keys)
    conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}",
        tuple(data.values()),
    )


def _upsert(conn: sqlite3.Connection, record: BaseModel, **scope: str) -> None:
    table, keys = _TABLES[type(record)]
    data = record.model_dump(mode="json")
    for field, value in data.items():
        if isinstance(value, (dict, list)):
            data[field] = json.dumps(value, allow_nan=False)

    if isinstance(record, models.Attempt):
        previous = conn.execute(
            "SELECT * FROM attempts WHERE attempt_id = ?", (record.attempt_id,)
        ).fetchone()
        locked = previous is not None and previous["submission_locked"]
        if locked and (
            record.state in _PRE_SUBMISSION_STATES
            or any(data[field] != previous[field] for field in _SUBMISSION_FIELDS)
        ):
            raise StateTransitionError("Submitted attempts cannot change the submission or mode.")
        data["submission_locked"] = int(bool(
            locked
            or record.submitted_at is not None
            or record.submission_hash is not None
            or record.state not in _PRE_SUBMISSION_STATES | {models.AttemptState.ABANDONED}
        ))

    if isinstance(record, models.ExerciseVersion):
        previous_ex = conn.execute(
            "SELECT * FROM exercise_versions WHERE exercise_version_id = ?",
            (record.exercise_version_id,),
        ).fetchone()
        if previous_ex is not None:
            has_attempt = conn.execute(
                "SELECT 1 FROM attempts WHERE exercise_version_id = ? LIMIT 1",
                (record.exercise_version_id,),
            ).fetchone()
            if has_attempt is not None and any(
                data[field] != previous_ex[field] for field in _FROZEN_EXERCISE_FIELDS
            ):
                raise StateTransitionError(
                    f"Exercise '{record.exercise_version_id}' already has attempts and cannot be edited; "
                    "create a new exercise version instead."
                )

    _upsert_row(conn, table, keys, data | scope)


def _key_filter(model: type[BaseModel], values: tuple[str, ...]) -> str:
    _, keys = _TABLES[model]
    if model is models.Review and len(values) == 1:
        keys = ("review_id",)
    if len(keys) != len(values):
        raise ValueError(f"Expected key values for {', '.join(keys)}")
    return " AND ".join(f"{key} = ?" for key in keys)


def _sanitize_fts5_query(query: str) -> str | None:
    """Convert raw user text into safe literal FTS5 phrase tokens."""
    cleaned = query.replace("\x00", " ")
    tokens = [
        f'"{token.replace(chr(34), chr(34) * 2)}"'
        for token in cleaned.split()
        if any(ch.isalnum() for ch in token)
    ]
    return " ".join(tokens) if tokens else None


def _check_mutable(model: type[BaseModel]) -> None:
    if model is models.LearningEvent:
        raise ValueError("Use EvidenceStore to write or delete learning events.")
    if model is models.Learner:
        raise ValueError("Use EvidenceStore.delete_scope to delete learners.")


class ForgeRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(
        self,
        record: BaseModel,
        *,
        project_id: str | None = None,
        learner_id: str | None = None,
        skill_id: str | None = None,
    ) -> None:
        if isinstance(record, models.LearningEvent):
            _check_mutable(type(record))
        scope = {
            field: value
            for field, value in (
                ("project_id", project_id), ("learner_id", learner_id), ("skill_id", skill_id)
            )
            if value is not None
        }
        allowed = {
            models.Source: {"project_id", "learner_id"},
        }
        if scope.keys() - allowed.get(type(record), set()):
            raise ValueError("Invalid scope for this record type.")
        with self.db.transaction() as conn:
            _upsert(conn, record, **scope)

    def get(self, model: type[M], *key: str) -> M | None:
        table, _ = _TABLES[model]
        where = _key_filter(model, key)
        with self.db.connection() as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE {where}", key).fetchone()
        return _record(model, row) if row is not None else None

    def list(self, model: type[M]) -> list[M]:
        table, keys = _TABLES[model]
        order = "sequence" if model is models.LearningEvent else ", ".join(keys)
        with self.db.connection() as conn:
            return [_record(model, row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]

    def delete(self, model: type[BaseModel], *key: str) -> bool:
        _check_mutable(model)
        table, _ = _TABLES[model]
        where = _key_filter(model, key)
        with self.db.transaction() as conn:
            removed = conn.execute(f"DELETE FROM {table} WHERE {where}", key).rowcount
            if model in (models.Source, models.Project) and removed:
                conn.execute("INSERT INTO source_chunks_fts(source_chunks_fts) VALUES ('rebuild')")
        return bool(removed)

    def upsert_source_chunks(self, chunks: Iterable[Mapping[str, str | None]]) -> None:
        with self.db.transaction() as conn:
            for chunk in chunks:
                columns = ("chunk_id", "source_id", "scope", "path_or_url", "title", "text")
                data = {field: chunk[field] for field in columns}
                source = conn.execute(
                    "SELECT project_id FROM sources WHERE source_id = ?", (data["source_id"],)
                ).fetchone()
                parent_project = source["project_id"] if source else None
                project_id = chunk.get("project_id") or parent_project
                if parent_project is not None and project_id != parent_project:
                    raise ValueError("Chunk project must match its source project.")
                _upsert_row(conn, "source_chunks", ("chunk_id",), data | {"project_id": project_id})

    def search_source_chunks_fts(
        self, query: str, *, project_id: str | None = None, scope: str | None = None, limit: int = 10
    ) -> list[dict[str, object]]:
        if limit < 0:
            raise ValueError("Search limit must be nonnegative.")
        if limit == 0:
            return []
        fts_query = _sanitize_fts5_query(query)
        if fts_query is None:
            return []
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT *, bm25(source_chunks_fts) AS score
                   FROM source_chunks_fts
                   WHERE source_chunks_fts MATCH ?
                     AND (? IS NULL OR project_id = ?)
                     AND (? IS NULL OR scope = ?)
                   ORDER BY score, chunk_id LIMIT ?""",
                (fts_query, project_id, project_id, scope, scope, limit),
            )
            return [dict(row) for row in rows]
