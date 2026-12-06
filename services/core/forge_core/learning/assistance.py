"""Assistance transitions retain the original mode and evidence history."""

from datetime import UTC, datetime

from forge_core.domain import AssistanceMode, Attempt, AttemptState, HintLevel
from forge_core.domain.models import HINT_ORDER
from forge_core.domain.state_machines import ensure_attempt_editable
from forge_core.errors import StateTransitionError, ValidationError


def _utc_timestamp(now_utc: datetime | str | None) -> str:
    if now_utc is None:
        return datetime.now(UTC).isoformat()
    instant = datetime.fromisoformat(now_utc) if isinstance(now_utc, str) else now_utc
    if instant.utcoffset() is None:
        raise ValidationError("Timestamp must include a timezone.")
    return instant.astimezone(UTC).isoformat()


def convert_attempt_to_assisted(
    attempt: Attempt,
    *,
    reason: str = "",
    now_utc: datetime | str | None = None,
) -> tuple[Attempt, dict]:
    """Explicitly classify an active attempt as assisted without mutating its mode."""
    ensure_attempt_editable(attempt)
    timestamp = _utc_timestamp(now_utc)
    updated = attempt.model_copy(update={"is_assisted": True, "updated_at": timestamp})
    return updated, {
        "attempt_id": attempt.attempt_id,
        "exercise_version_id": attempt.exercise_version_id,
        "mode": attempt.mode.value,
        "is_assisted": True,
        "reason": reason,
        "occurred_at": timestamp,
    }


def request_hint(
    attempt: Attempt,
    requested_level: HintLevel,
    *,
    convert_to_assisted: bool = False,
    now_utc: datetime | str | None = None,
) -> tuple[Attempt, dict]:
    ensure_attempt_editable(attempt)
    conversion = attempt.mode == AssistanceMode.INDEPENDENT and not attempt.is_assisted
    if conversion and not convert_to_assisted:
        raise StateTransitionError("Convert this independent attempt to assisted before requesting a hint.")
    timestamp = _utc_timestamp(now_utc)
    entry = {"level": requested_level.value, "occurred_at": timestamp}
    updated = attempt.model_copy(update={
        "is_assisted": attempt.is_assisted or conversion or requested_level != HintLevel.H0,
        "solution_revealed": attempt.solution_revealed or requested_level == HintLevel.H4,
        "highest_hint_level": max(attempt.highest_hint_level, requested_level, key=HINT_ORDER.__getitem__),
        "updated_at": timestamp,
        "hint_history": [*attempt.hint_history, entry],
    })
    return updated, {
        **entry,
        "attempt_id": attempt.attempt_id,
        "exercise_version_id": attempt.exercise_version_id,
        "converted_to_assisted": conversion,
        "solution_revealed": updated.solution_revealed,
    }


def reveal_solution(
    attempt: Attempt,
    *,
    convert_to_assisted: bool = False,
    after_submission: bool = False,
    now_utc: datetime | str | None = None,
) -> tuple[Attempt, dict]:
    """Reveal the complete solution (H4) on an active attempt or after submission."""
    if not after_submission:
        return request_hint(attempt, HintLevel.H4, convert_to_assisted=convert_to_assisted, now_utc=now_utc)
    if attempt.state not in (AttemptState.SUBMITTED, AttemptState.EVALUATING, AttemptState.GRADED):
        raise StateTransitionError(
            f"Attempt '{attempt.attempt_id}' is '{attempt.state.value}' and cannot unlock post-submission solution."
        )
    if attempt.mode == AssistanceMode.INDEPENDENT and attempt.state != AttemptState.GRADED:
        raise StateTransitionError("Independent attempts cannot reveal solutions before grading completes.")
    timestamp = _utc_timestamp(now_utc)
    updated = attempt.model_copy(update={"solution_revealed": True, "updated_at": timestamp})
    return updated, {
        "attempt_id": attempt.attempt_id,
        "exercise_version_id": attempt.exercise_version_id,
        "after_submission": True,
        "solution_revealed": True,
        "occurred_at": timestamp,
    }
