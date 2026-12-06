"""Versioned Bayesian knowledge tracing for independent binary observations."""

import math

from forge_core.domain import AssistanceMode, Attempt, AttemptState, BKTParams, Grade, HintLevel, SelfAttestation
from forge_core.errors import ValidationError

EPSILON = 1e-6
MODEL_VERSION = "bkt-v1"


class LearnerModel:
    @staticmethod
    def update(p: float, correct: bool, *, params: BKTParams,
               assessment_kind: str = "practice") -> tuple[float, float, str]:
        if (
            not all(math.isfinite(x) for x in (params.p0, params.T, params.G, params.S))
            or not (0 < params.p0 < 1 and 0 <= params.T < 1 and 0 < params.G < 1 and 0 < params.S < 1)
            or params.G + params.S >= 1
        ):
            raise ValidationError("BKT probabilities must be in (0, 1) (with T in [0, 1)) and guess + slip must be below 1.")
        if not math.isfinite(p):
            raise ValidationError("BKT input must be finite.")
        p = min(1 - EPSILON, max(EPSILON, p))
        learned, unlearned = (1 - params.S, params.G) if correct else (params.S, 1 - params.G)
        posterior = p * learned / (p * learned + (1 - p) * unlearned)
        transition = 0.0 if assessment_kind in ("diagnostic", "delayed_review") else params.T
        updated = min(1 - EPSILON, max(EPSILON, posterior + (1 - posterior) * transition))
        outcome = "Correct" if correct else "Incorrect"
        return posterior, updated, (
            f"{outcome} {assessment_kind} evidence changed p from {p:.6g} to {updated:.6g} "
            f"(posterior {posterior:.6g}, guess {params.G:g}, slip {params.S:g}, transition {transition:g})."
        )


def is_bkt_eligible(attempt: Attempt, grade: Grade, *, prior_graded_exercises: set[str],
                    revealed_exercises: set[str]) -> tuple[bool, str]:
    if grade.attempt_id != attempt.attempt_id:
        return False, "Grade belongs to another attempt."
    if attempt.state in (AttemptState.ABANDONED, AttemptState.EVALUATION_FAILED):
        return False, f"Attempt state '{attempt.state.value}' is ineligible."
    if attempt.solution_revealed or attempt.exercise_version_id in revealed_exercises:
        return False, "Solution already revealed."
    if attempt.mode in (AssistanceMode.TUTOR, AssistanceMode.BUILD) or attempt.is_assisted or attempt.highest_hint_level != HintLevel.H0:
        return False, "Assisted attempt."
    if attempt.exercise_version_id in prior_graded_exercises:
        return False, "Previously graded exercise version."
    if attempt.self_attestation not in (SelfAttestation.INDEPENDENT, SelfAttestation.DOCS_ONLY):
        return False, "Missing independent attestation."
    if grade.result not in ("pass", "fail") or grade.correct is None:
        return False, f"No binary outcome ({grade.result})."
    if grade.provisional or grade.disagreement_flag or grade.uncertainty != "low":
        return False, "Provisional, disputed or uncertain grade."
    if grade.correct != (grade.result == "pass"):
        return False, "Grade result contradicts correctness."
    if grade.result == "pass" and any(item.mandatory and not item.passed for item in grade.evidence):
        return False, "Unresolved mandatory rubric failure."
    return True, "First independently graded exercise version."
