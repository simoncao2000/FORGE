"""Append-only event ledger, deterministic replay, backup/restore, and scoped deletion."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from forge_core.domain import models
from forge_core.domain.events import DomainEvent, EventType
from forge_core.errors import NotFoundError, ValidationError
from forge_core.storage.db import Database
from forge_core.storage.repositories import _record, _upsert

ReplayReducer = Callable[
    [list[models.LearningEvent]],
    tuple[list[models.MasteryView], list[models.Review]],
]


def _fetch_events(
    conn: sqlite3.Connection,
    learner_id: str | None = None,
    *,
    event_type: str | None = None,
) -> list[models.LearningEvent]:
    rows = conn.execute(
        """SELECT * FROM learning_events
           WHERE (? IS NULL OR learner_id = ?)
             AND (? IS NULL OR event_type = ?)
           ORDER BY sequence ASC""",
        (learner_id, learner_id, event_type, event_type),
    ).fetchall()
    return [_record(models.LearningEvent, row) for row in rows]


def _append_in_tx(conn: sqlite3.Connection, event: DomainEvent) -> tuple[models.LearningEvent, bool]:
    existing = conn.execute(
        "SELECT * FROM learning_events WHERE idempotency_key = ?",
        (event.idempotency_key,),
    ).fetchone()
    if existing is not None:
        return _record(models.LearningEvent, existing), False

    event_id = f"evt_{uuid.uuid4().hex}"
    payload_json = json.dumps(event.payload, allow_nan=False, sort_keys=True)
    cursor = conn.execute(
        """INSERT INTO learning_events (
               event_id, learner_id, event_type, payload, schema_version, occurred_at, idempotency_key
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            event_id,
            event.learner_id,
            event.event_type.value,
            payload_json,
            event.schema_version,
            event.occurred_at,
            event.idempotency_key,
        ),
    )
    row = conn.execute(
        "SELECT * FROM learning_events WHERE sequence = ?",
        (cursor.lastrowid,),
    ).fetchone()
    assert row is not None
    return _record(models.LearningEvent, row), True


def _replay_in_tx(
    conn: sqlite3.Connection,
    reducer_fn: ReplayReducer,
    *,
    learner_id: str | None = None,
) -> dict[str, int]:
    events = _fetch_events(conn, learner_id)
    mastery_views, reviews = reducer_fn(events)
    if learner_id is not None:
        for view in mastery_views:
            if view.learner_id != learner_id:
                raise ValidationError(
                    f"Replay produced MasteryView for '{view.learner_id}' during scoped replay for '{learner_id}'."
                )
        for review in reviews:
            if review.learner_id != learner_id:
                raise ValidationError(
                    f"Replay produced Review for '{review.learner_id}' during scoped replay for '{learner_id}'."
                )
        conn.execute("DELETE FROM mastery_views WHERE learner_id = ?", (learner_id,))
        conn.execute("DELETE FROM reviews WHERE learner_id = ?", (learner_id,))
    else:
        conn.execute("DELETE FROM mastery_views")
        conn.execute("DELETE FROM reviews")

    for view in mastery_views:
        _upsert(conn, view)
    for review in reviews:
        _upsert(conn, review)

    return {
        "events": len(events),
        "mastery_views": len(mastery_views),
        "reviews": len(reviews),
    }


def _delete_by_ids(conn: sqlite3.Connection, table: str, column: str, ids: Iterable[str]) -> int:
    items = list(dict.fromkeys(ids))
    if not items:
        return 0
    total = 0
    for start in range(0, len(items), 500):
        batch = items[start : start + 500]
        placeholders = ", ".join("?" for _ in batch)
        total += conn.execute(f"DELETE FROM {table} WHERE {column} IN ({placeholders})", batch).rowcount
    return total


def _remove_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def _delete_attempts(conn: sqlite3.Connection, attempt_ids: Iterable[str], counts: dict[str, int]) -> None:
    ids = list(dict.fromkeys(attempt_ids))
    counts["runs"] += _delete_by_ids(conn, "runs", "attempt_id", ids)
    counts["grades"] += _delete_by_ids(conn, "grades", "attempt_id", ids)
    counts["attempts"] += _delete_by_ids(conn, "attempts", "attempt_id", ids)


def _delete_full_learner(conn: sqlite3.Connection, learner_id: str, counts: dict[str, int]) -> None:
    attempt_ids = [r[0] for r in conn.execute("SELECT attempt_id FROM attempts WHERE learner_id = ?", (learner_id,))]
    source_ids = [r[0] for r in conn.execute("SELECT source_id FROM sources WHERE learner_id = ?", (learner_id,))]
    _delete_attempts(conn, attempt_ids, counts)
    counts["sessions"] = conn.execute("DELETE FROM sessions WHERE learner_id = ?", (learner_id,)).rowcount
    counts["decisions"] = conn.execute("DELETE FROM decisions WHERE learner_id = ?", (learner_id,)).rowcount
    counts["source_chunks"] = _delete_by_ids(conn, "source_chunks", "source_id", source_ids)
    counts["sources"] = conn.execute("DELETE FROM sources WHERE learner_id = ?", (learner_id,)).rowcount
    counts["model_calls"] = conn.execute("DELETE FROM model_calls WHERE learner_id = ?", (learner_id,)).rowcount
    counts["learning_events"] = conn.execute("DELETE FROM learning_events WHERE learner_id = ?", (learner_id,)).rowcount
    counts["mastery_views"] = conn.execute("DELETE FROM mastery_views WHERE learner_id = ?", (learner_id,)).rowcount
    counts["reviews"] = conn.execute("DELETE FROM reviews WHERE learner_id = ?", (learner_id,)).rowcount
    counts["learners"] = conn.execute("DELETE FROM learners WHERE learner_id = ?", (learner_id,)).rowcount


def _delete_project_scope(
    conn: sqlite3.Connection, learner_id: str, project_id: str, counts: dict[str, int]
) -> set[str]:
    snapshot_ids = [r[0] for r in conn.execute("SELECT snapshot_id FROM snapshots WHERE project_id = ?", (project_id,))]
    decision_ids = [
        r[0]
        for r in conn.execute(
            "SELECT decision_id FROM decisions WHERE learner_id = ? AND project_id = ?",
            (learner_id, project_id),
        )
    ]
    session_ids = [
        r[0]
        for r in conn.execute(
            "SELECT session_id FROM sessions WHERE learner_id = ? AND project_id = ?",
            (learner_id, project_id),
        )
    ]
    attempt_rows = conn.execute(
        """SELECT attempt_id, skill_id FROM attempts
           WHERE learner_id = ?
             AND session_id IN (SELECT session_id FROM sessions WHERE learner_id = ? AND project_id = ?)""",
        (learner_id, learner_id, project_id),
    ).fetchall()
    attempt_ids = {row["attempt_id"] for row in attempt_rows}
    affected_skills = {row["skill_id"] for row in attempt_rows}

    snapshot_set, decision_set, session_set = set(snapshot_ids), set(decision_ids), set(session_ids)
    event_ids: list[str] = []
    for row in conn.execute("SELECT event_id, payload FROM learning_events WHERE learner_id = ?", (learner_id,)):
        payload = json.loads(row["payload"])
        if (
            payload.get("project_id") == project_id
            or payload.get("snapshot_id") in snapshot_set
            or payload.get("decision_id") in decision_set
            or payload.get("session_id") in session_set
            or payload.get("attempt_id") in attempt_ids
        ):
            event_ids.append(row["event_id"])
            if isinstance(payload.get("skill_id"), str):
                affected_skills.add(payload["skill_id"])
            if isinstance(payload.get("attempt_id"), str):
                attempt_ids.add(payload["attempt_id"])

    source_ids = [
        r[0]
        for r in conn.execute(
            "SELECT source_id FROM sources WHERE project_id = ? AND (learner_id IS NULL OR learner_id = ?)",
            (project_id, learner_id),
        )
    ]
    counts["project_skills"] = _delete_by_ids(conn, "project_skills", "snapshot_id", snapshot_ids)
    counts["decisions"] = _delete_by_ids(conn, "decisions", "decision_id", decision_ids)
    counts["snapshots"] = _delete_by_ids(conn, "snapshots", "snapshot_id", snapshot_ids)
    counts["source_chunks"] = _delete_by_ids(conn, "source_chunks", "source_id", source_ids)
    counts["source_chunks"] += conn.execute("DELETE FROM source_chunks WHERE project_id = ?", (project_id,)).rowcount
    counts["sources"] = _delete_by_ids(conn, "sources", "source_id", source_ids)
    counts["model_calls"] = conn.execute(
        "DELETE FROM model_calls WHERE project_id = ? AND (learner_id IS NULL OR learner_id = ?)",
        (project_id, learner_id),
    ).rowcount
    _delete_attempts(conn, attempt_ids, counts)
    counts["sessions"] = _delete_by_ids(conn, "sessions", "session_id", session_ids)
    counts["learning_events"] = _delete_by_ids(conn, "learning_events", "event_id", event_ids)
    return affected_skills


def _delete_skill_scope(
    conn: sqlite3.Connection, learner_id: str, skill_id: str, counts: dict[str, int]
) -> set[str]:
    attempt_ids = {
        r[0]
        for r in conn.execute(
            "SELECT attempt_id FROM attempts WHERE learner_id = ? AND skill_id = ?",
            (learner_id, skill_id),
        )
    }
    event_ids = [
        row["event_id"]
        for row in conn.execute("SELECT event_id, payload FROM learning_events WHERE learner_id = ?", (learner_id,))
        if (p := json.loads(row["payload"])).get("skill_id") == skill_id or p.get("attempt_id") in attempt_ids
    ]
    counts["project_skills"] = conn.execute("DELETE FROM project_skills WHERE skill_id = ?", (skill_id,)).rowcount
    counts["model_calls"] = conn.execute(
        "DELETE FROM model_calls WHERE learner_id = ? AND skill_id = ?", (learner_id, skill_id)
    ).rowcount
    _delete_attempts(conn, attempt_ids, counts)
    counts["learning_events"] = _delete_by_ids(conn, "learning_events", "event_id", event_ids)
    counts["mastery_views"] = conn.execute(
        "DELETE FROM mastery_views WHERE learner_id = ? AND skill_id = ?", (learner_id, skill_id)
    ).rowcount
    counts["reviews"] = conn.execute(
        "DELETE FROM reviews WHERE learner_id = ? AND skill_id = ?", (learner_id, skill_id)
    ).rowcount
    return {skill_id}


def _delete_project_skill_scope(
    conn: sqlite3.Connection, learner_id: str, project_id: str, skill_id: str, counts: dict[str, int]
) -> set[str]:
    snapshot_ids = [r[0] for r in conn.execute("SELECT snapshot_id FROM snapshots WHERE project_id = ?", (project_id,))]
    session_ids = [
        r[0]
        for r in conn.execute(
            "SELECT session_id FROM sessions WHERE learner_id = ? AND project_id = ?",
            (learner_id, project_id),
        )
    ]
    attempt_ids = {
        r[0]
        for r in conn.execute(
            """SELECT attempt_id FROM attempts
               WHERE learner_id = ? AND skill_id = ?
                 AND session_id IN (SELECT session_id FROM sessions WHERE learner_id = ? AND project_id = ?)""",
            (learner_id, skill_id, learner_id, project_id),
        )
    }
    snapshot_set, session_set = set(snapshot_ids), set(session_ids)
    event_ids: list[str] = []
    for row in conn.execute("SELECT event_id, payload FROM learning_events WHERE learner_id = ?", (learner_id,)):
        payload = json.loads(row["payload"])
        in_project = (
            payload.get("project_id") == project_id
            or payload.get("snapshot_id") in snapshot_set
            or payload.get("session_id") in session_set
        )
        if payload.get("attempt_id") in attempt_ids or (payload.get("skill_id") == skill_id and in_project):
            event_ids.append(row["event_id"])

    if snapshot_ids:
        placeholders = ", ".join("?" for _ in snapshot_ids)
        counts["project_skills"] = conn.execute(
            f"DELETE FROM project_skills WHERE skill_id = ? AND snapshot_id IN ({placeholders})",
            [skill_id, *snapshot_ids],
        ).rowcount
    counts["model_calls"] = conn.execute(
        """DELETE FROM model_calls
           WHERE (learner_id IS NULL OR learner_id = ?) AND project_id = ? AND skill_id = ?""",
        (learner_id, project_id, skill_id),
    ).rowcount
    _delete_attempts(conn, attempt_ids, counts)
    counts["learning_events"] = _delete_by_ids(conn, "learning_events", "event_id", event_ids)
    return {skill_id}


class EvidenceStore:
    """Append-only event ledger with idempotency, replay, atomic backups, and scoped deletion."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def append(self, event: DomainEvent) -> tuple[models.LearningEvent, bool]:
        with self.db.transaction() as conn:
            return _append_in_tx(conn, event)

    def list_events(
        self,
        learner_id: str | None = None,
        *,
        event_type: str | None = None,
    ) -> list[models.LearningEvent]:
        with self.db.connection() as conn:
            return _fetch_events(conn, learner_id, event_type=event_type)

    def replay(
        self,
        reducer_fn: ReplayReducer,
        *,
        learner_id: str | None = None,
    ) -> dict[str, int]:
        with self.db.transaction() as conn:
            return _replay_in_tx(conn, reducer_fn, learner_id=learner_id)

    def backup(self, dest_path: Path) -> Path:
        dest = Path(dest_path)
        if dest.exists() and dest.is_dir():
            raise ValidationError(f"Backup destination must be a file path, not a directory: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with self.db.connection() as src_conn, closing(sqlite3.connect(tmp_path)) as dst_conn:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            os.replace(tmp_path, dest)
            _remove_sidecars(dest)
            return dest
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def restore(backup_path: Path, target_db_path: Path) -> Path:
        src = Path(backup_path)
        target = Path(target_db_path)
        if not src.is_file():
            raise NotFoundError(f"Backup file not found: {src}")
        if src.stat().st_size == 0:
            raise ValidationError(f"Backup file is empty: {src}")

        try:
            with closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)) as check_conn:
                rows = check_conn.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.DatabaseError as exc:
            raise ValidationError(f"Backup integrity check failed: {exc}") from exc
        if rows != [("ok",)]:
            raise ValidationError(f"Backup integrity check failed: {rows}")

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with (
                closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)) as src_conn,
                closing(sqlite3.connect(tmp_path)) as dst_conn,
            ):
                src_conn.backup(dst_conn)
                dst_conn.commit()
            os.replace(tmp_path, target)
            _remove_sidecars(target)
            return target
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def delete_scope(
        self,
        learner_id: str,
        *,
        project_id: str | None = None,
        skill_id: str | None = None,
        reducer_fn: ReplayReducer | None = None,
    ) -> dict[str, int]:
        counts: dict[str, int] = {
            "snapshots": 0,
            "project_skills": 0,
            "decisions": 0,
            "source_chunks": 0,
            "sources": 0,
            "model_calls": 0,
            "learning_events": 0,
            "attempts": 0,
            "runs": 0,
            "grades": 0,
            "mastery_views": 0,
            "reviews": 0,
        }
        with self.db.transaction() as conn:
            learner_exists = (
                conn.execute("SELECT 1 FROM learners WHERE learner_id = ?", (learner_id,)).fetchone() is not None
            )

            if project_id is None and skill_id is None:
                _delete_full_learner(conn, learner_id, counts)
                return counts

            if project_id is not None and skill_id is None:
                affected_skills = _delete_project_scope(conn, learner_id, project_id, counts)
            elif project_id is None and skill_id is not None:
                affected_skills = _delete_skill_scope(conn, learner_id, skill_id, counts)
            else:
                assert project_id is not None and skill_id is not None
                affected_skills = _delete_project_skill_scope(conn, learner_id, project_id, skill_id, counts)

            if reducer_fn is None and affected_skills:
                remaining_skills = {
                    json.loads(row["payload"]).get("skill_id")
                    for row in conn.execute(
                        "SELECT payload FROM learning_events WHERE learner_id = ? AND event_type != ?",
                        (learner_id, EventType.DATA_DELETED.value),
                    )
                }
                remaining_skills.update(
                    row[0]
                    for row in conn.execute(
                        "SELECT DISTINCT skill_id FROM attempts WHERE learner_id = ?",
                        (learner_id,),
                    )
                )
                for sid in affected_skills - remaining_skills:
                    counts["mastery_views"] += conn.execute(
                        "DELETE FROM mastery_views WHERE learner_id = ? AND skill_id = ?",
                        (learner_id, sid),
                    ).rowcount
                    counts["reviews"] += conn.execute(
                        "DELETE FROM reviews WHERE learner_id = ? AND skill_id = ?",
                        (learner_id, sid),
                    ).rowcount

            if learner_exists:
                _append_in_tx(
                    conn,
                    DomainEvent(
                        event_type=EventType.DATA_DELETED,
                        learner_id=learner_id,
                        payload={"project_id": project_id, "skill_id": skill_id, "deleted": counts},
                        occurred_at=datetime.now(UTC).isoformat(),
                        idempotency_key=f"data-deleted:{uuid.uuid4().hex}",
                    ),
                )
                if reducer_fn is not None:
                    _replay_in_tx(conn, reducer_fn, learner_id=learner_id)

        return counts
