"""Canonical domain event definitions for the append-only EvidenceStore."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class EventType(StrEnum):
    ATTEMPT_STARTED = "AttemptStarted"
    HINT_REVEALED = "HintRevealed"
    SOLUTION_REVEALED = "SolutionRevealed"
    ATTEMPT_CONVERTED_TO_ASSISTED = "AttemptConvertedToAssisted"
    ATTEMPT_SUBMITTED = "AttemptSubmitted"
    ATTEMPT_ABANDONED = "AttemptAbandoned"
    RUN_COMPLETED = "RunCompleted"
    GRADE_ACCEPTED = "GradeAccepted"
    GRADE_SUPERSEDED = "GradeSuperseded"
    REVIEW_SCHEDULED = "ReviewScheduled"
    REVIEW_COMPLETED = "ReviewCompleted"
    DECISION_RECORDED = "DecisionRecorded"
    SNAPSHOT_IMPORTED = "SnapshotImported"
    DATA_DELETED = "DataDeleted"
    SKILL_AUTHORED = "SkillAuthored"
    PREREQUISITE_UPDATED = "PrerequisiteUpdated"
    EXERCISE_AUTHORED = "ExerciseAuthored"
    OBJECTIVES_UPDATED = "ObjectivesUpdated"
    CONTENT_PURGED = "ContentPurged"


class DomainEvent(BaseModel):
    event_type: EventType
    learner_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    schema_version: int = 1
    occurred_at: str
    idempotency_key: str
