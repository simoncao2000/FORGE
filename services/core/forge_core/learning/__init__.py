"""FORGE deterministic learning engine: curriculum graph, BKT, assistance, mastery, reviews, evaluation."""

from forge_core.learning.assistance import convert_attempt_to_assisted, request_hint, reveal_solution
from forge_core.learning.bkt import EPSILON, MODEL_VERSION, LearnerModel, is_bkt_eligible
from forge_core.learning.evaluation import (
    DEFAULT_LIMITATIONS,
    LearningEvaluationReport,
    MetricRate,
    SkillEvaluationSummary,
    evaluate_learning_effectiveness,
)
from forge_core.learning.graph import (
    CurriculumExercise,
    CurriculumGraph,
    CurriculumSkill,
    build_curriculum_graph,
    compute_content_hash,
    validate_prerequisite_edge,
)
from forge_core.learning.mastery import effective_display_label, replay_learning_state
from forge_core.learning.ml_lab import MLLabResult, compute_bkt_trace, run_ml_learning_lab
from forge_core.learning.scheduler import DailyPlan, Recommendation, Scheduler, review_date, schedule_review, utc

__all__ = [
    "CurriculumExercise",
    "CurriculumGraph",
    "CurriculumSkill",
    "DEFAULT_LIMITATIONS",
    "DailyPlan",
    "EPSILON",
    "LearnerModel",
    "LearningEvaluationReport",
    "MLLabResult",
    "MODEL_VERSION",
    "MetricRate",
    "Recommendation",
    "Scheduler",
    "SkillEvaluationSummary",
    "build_curriculum_graph",
    "compute_content_hash",
    "compute_bkt_trace",
    "convert_attempt_to_assisted",
    "effective_display_label",
    "evaluate_learning_effectiveness",
    "is_bkt_eligible",
    "replay_learning_state",
    "request_hint",
    "reveal_solution",
    "review_date",
    "run_ml_learning_lab",
    "schedule_review",
    "utc",
    "validate_prerequisite_edge",
]
