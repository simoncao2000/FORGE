"""Deterministic Session and Attempt state machines."""

from __future__ import annotations

from forge_core.domain.models import (
    AssistanceMode,
    Attempt,
    AttemptState,
    SessionStage,
)
from forge_core.errors import StateTransitionError

SESSION_STAGE_ORDER: tuple[SessionStage, ...] = (
    SessionStage.DIAGNOSE,
    SessionStage.TEACH,
    SessionStage.PREDICT,
    SessionStage.PRACTICE,
    SessionStage.FEEDBACK,
    SessionStage.TRANSFER,
    SessionStage.SCHEDULE,
)

ATTEMPT_TRANSITIONS: dict[AttemptState, set[AttemptState]] = {
    AttemptState.CREATED: {AttemptState.ACTIVE, AttemptState.ABANDONED},
    AttemptState.ACTIVE: {AttemptState.SUBMITTED, AttemptState.ABANDONED},
    AttemptState.SUBMITTED: {AttemptState.EVALUATING, AttemptState.ABANDONED},
    AttemptState.EVALUATING: {AttemptState.GRADED, AttemptState.EVALUATION_FAILED},
    AttemptState.EVALUATION_FAILED: {AttemptState.EVALUATING, AttemptState.ABANDONED},
    AttemptState.GRADED: {AttemptState.EVALUATING},  # Only via explicit regrade
    AttemptState.ABANDONED: set(),
}


def transition_attempt_state(current: AttemptState, target: AttemptState, *, regrade: bool = False) -> AttemptState:
    """Validate attempt state machine transition."""
    if current == AttemptState.GRADED and target == AttemptState.EVALUATING and not regrade:
        raise StateTransitionError("Graded attempts can only transition to evaluating via explicit regrade.")
    allowed = ATTEMPT_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise StateTransitionError(
            f"Invalid attempt state transition: '{current.value}' -> '{target.value}'."
        )
    return target


def ensure_attempt_editable(attempt: Attempt) -> None:
    """Only active attempts accept edits or hints (Section 6.3)."""
    if attempt.state != AttemptState.ACTIVE:
        raise StateTransitionError(
            f"Attempt '{attempt.attempt_id}' is '{attempt.state.value}' and cannot accept edits or hints."
        )


def ensure_mode_immutable(attempt: Attempt, requested_mode: AssistanceMode) -> None:
    """Attempt mode is immutable after creation unless explicitly converted to assisted."""
    if attempt.mode != requested_mode:
        raise StateTransitionError(
            f"Attempt mode is immutable ('{attempt.mode.value}'); cannot silently change to '{requested_mode.value}'."
        )


def transition_session_stage(
    current: SessionStage,
    target: SessionStage,
    *,
    allow_skip: bool = False,
) -> SessionStage:
    """Validate learning loop stage transition with optional skip support."""
    if current == target:
        return target
    idx_cur = SESSION_STAGE_ORDER.index(current)
    idx_tgt = SESSION_STAGE_ORDER.index(target)
    if idx_tgt == idx_cur + 1:
        return target
    if allow_skip and idx_tgt > idx_cur:
        return target
    # Allow returning to teach/practice on feedback retry
    if current == SessionStage.FEEDBACK and target in (SessionStage.TEACH, SessionStage.PRACTICE):
        return target
    raise StateTransitionError(
        f"Invalid session stage transition from '{current.value}' to '{target.value}'."
    )
