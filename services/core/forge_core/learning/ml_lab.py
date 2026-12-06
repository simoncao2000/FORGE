"""Section 7.5 ML Learning Lab: manual vs code BKT trace and reproducible classifier comparison."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, confusion_matrix, log_loss
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from forge_core.config import resolve_repo_root
from forge_core.domain import BKTParams
from forge_core.errors import ValidationError
from forge_core.learning.bkt import EPSILON, LearnerModel

FEATURE_COLUMNS: tuple[str, ...] = (
    "prior_successes",
    "prior_failures",
    "bkt_p",
    "elapsed_days",
    "difficulty",
)

SYNTHETIC_DISCLAIMER = (
    "Bundled toy dataset labeled synthetic=true for instructional inspection only. "
    "Results demonstrate BKT updates, train/test separation, baselines, and confusion matrices; "
    "never use synthetic fixtures to substantiate real learner mastery or model quality."
)


class BKTTraceStep(BaseModel):
    step: int
    label: str
    assessment_kind: str
    p_before: float
    correct: bool
    manual_posterior: float
    manual_updated_p: float
    code_posterior: float
    code_updated_p: float
    matches_code: bool
    explanation: str


class ModelEvalResult(BaseModel):
    model_name: str
    accuracy: float
    log_loss: float
    brier_score: float
    confusion_matrix: list[list[int]] = Field(description="[[tn, fp], [fn, tp]]")
    positive_predictions: int
    mean_predicted_prob: float


class MLLabResult(BaseModel):
    synthetic: bool = True
    disclaimer: str = SYNTHETIC_DISCLAIMER
    dataset_path: str
    seed: int
    split_strategy: str = "chronological"
    feature_columns: list[str]
    total_rows: int
    train_count: int
    test_count: int
    train_positive_rate: float
    test_positive_rate: float
    bkt_params: BKTParams
    bkt_trace: list[BKTTraceStep]
    models: dict[str, ModelEvalResult]
    why_they_differ: list[str]


def _default_dataset_path() -> Path:
    return resolve_repo_root() / "content" / "fixtures" / "ml_synthetic_events.csv"


def _manual_bkt_step(
    p_before: float,
    correct: bool,
    *,
    params: BKTParams,
    assessment_kind: str,
) -> tuple[float, float]:
    p_clamped = min(1.0 - EPSILON, max(EPSILON, p_before))
    if correct:
        num = p_clamped * (1.0 - params.S)
        den = num + (1.0 - p_clamped) * params.G
    else:
        num = p_clamped * params.S
        den = num + (1.0 - p_clamped) * (1.0 - params.G)
    posterior = num / den
    transition = 0.0 if assessment_kind in ("diagnostic", "delayed_review") else params.T
    updated = min(1.0 - EPSILON, max(EPSILON, posterior + (1.0 - posterior) * transition))
    return posterior, updated


def compute_bkt_trace(params: BKTParams | None = None) -> list[BKTTraceStep]:
    """Compare step-by-step hand BKT math directly against LearnerModel.update."""
    cfg = params or BKTParams()
    scenarios = [
        (1, "Practice pass from p0=0.25 (A09)", "practice", cfg.p0, True),
        (2, "Second practice pass crosses 0.85 threshold", "practice", None, True),
        (3, "Delayed review slip pulls estimate down (T=0)", "delayed_review", None, False),
        (4, "Pure diagnostic pass from p0=0.25 (A11, T=0)", "diagnostic", cfg.p0, True),
        (5, "Practice failure from p0=0.25 (A10)", "practice", cfg.p0, False),
    ]
    trace: list[BKTTraceStep] = []
    running_p = cfg.p0
    for step_num, label, kind, explicit_p, correct in scenarios:
        p_in = running_p if explicit_p is None else explicit_p
        man_post, man_upd = _manual_bkt_step(p_in, correct, params=cfg, assessment_kind=kind)
        code_post, code_upd, explanation = LearnerModel.update(
            p_in, correct, params=cfg, assessment_kind=kind
        )
        running_p = code_upd
        trace.append(
            BKTTraceStep(
                step=step_num,
                label=label,
                assessment_kind=kind,
                p_before=p_in,
                correct=correct,
                manual_posterior=man_post,
                manual_updated_p=man_upd,
                code_posterior=code_post,
                code_updated_p=code_upd,
                matches_code=(abs(man_post - code_post) < 1e-12 and abs(man_upd - code_upd) < 1e-12),
                explanation=explanation,
            )
        )
    return trace


def _load_synthetic_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValidationError(f"ML lab dataset not found at {path}.")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValidationError(f"ML lab dataset at {path} is empty.")
        required = set(FEATURE_COLUMNS) | {"outcome", "synthetic"}
        missing = sorted(required - set(reader.fieldnames))
        if missing:
            raise ValidationError(f"ML lab dataset missing required columns: {', '.join(missing)}.")
        rows = list(reader)
    if len(rows) < 20:
        raise ValidationError(f"ML lab dataset needs at least 20 rows, found {len(rows)}.")
    for idx, row in enumerate(rows):
        if str(row.get("synthetic", "")).strip().lower() not in ("true", "1", "yes"):
            raise ValidationError(
                f"ML lab dataset row {idx} is not explicitly labeled synthetic=true."
            )
    if "timestamp" in (rows[0].keys()):
        rows.sort(key=lambda r: (r["timestamp"], int(r.get("event_index", 0))))
    return rows


def _score_predictions(name: str, y_true: np.ndarray, y_prob: np.ndarray) -> ModelEvalResult:
    clipped = np.clip(y_prob, EPSILON, 1.0 - EPSILON)
    y_pred = (clipped >= 0.5).astype(int)
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    return ModelEvalResult(
        model_name=name,
        accuracy=float(accuracy_score(y_true, y_pred)),
        log_loss=float(log_loss(y_true, clipped, labels=[0, 1])),
        brier_score=float(brier_score_loss(y_true, clipped)),
        confusion_matrix=[[int(v) for v in row] for row in cm.tolist()],
        positive_predictions=int(y_pred.sum()),
        mean_predicted_prob=float(clipped.mean()),
    )


def run_ml_learning_lab(csv_path: Path | None = None, seed: int = 42) -> MLLabResult:
    """Run the reproducible Section 7.5 ML Learning Lab on bundled synthetic toy events."""
    dataset_path = Path(csv_path) if csv_path is not None else _default_dataset_path()
    rows = _load_synthetic_rows(dataset_path)

    x_all = np.array(
        [[float(row[col]) for col in FEATURE_COLUMNS] for row in rows],
        dtype=float,
    )
    y_all = np.array([int(row["outcome"]) for row in rows], dtype=int)
    if not set(np.unique(y_all)).issubset({0, 1}):
        raise ValidationError("ML lab outcome column must contain binary 0/1 labels.")

    # Chronological 70/30 split prevents future events from leaking into earlier training rows.
    x_train, x_test, y_train, y_test = train_test_split(
        x_all, y_all, test_size=0.30, shuffle=False
    )
    if len(np.unique(y_train)) < 2 or len(np.unique(y_test)) < 2:
        raise ValidationError("Both train and test splits must contain positive and negative outcomes.")

    params = BKTParams()
    train_rate = float(y_train.mean())
    const_probs = np.full(len(y_test), train_rate, dtype=float)

    bkt_col_idx = FEATURE_COLUMNS.index("bkt_p")
    bkt_test_p = np.clip(x_test[:, bkt_col_idx], EPSILON, 1.0 - EPSILON)
    bkt_probs = bkt_test_p * (1.0 - params.S) + (1.0 - bkt_test_p) * params.G

    clf = Pipeline(
        steps=[
            ("scaler", StandardScaler()),
            ("classifier", LogisticRegression(random_state=seed, max_iter=1000)),
        ]
    )
    clf.fit(x_train, y_train)
    logreg_probs = clf.predict_proba(x_test)[:, 1]

    models = {
        "constant_rate": _score_predictions("constant_rate", y_test, const_probs),
        "bkt_baseline": _score_predictions("bkt_baseline", y_test, bkt_probs),
        "logistic_regression": _score_predictions("logistic_regression", y_test, logreg_probs),
    }

    return MLLabResult(
        synthetic=True,
        disclaimer=SYNTHETIC_DISCLAIMER,
        dataset_path=dataset_path.as_posix(),
        seed=seed,
        split_strategy="chronological",
        feature_columns=list(FEATURE_COLUMNS),
        total_rows=len(rows),
        train_count=len(y_train),
        test_count=len(y_test),
        train_positive_rate=train_rate,
        test_positive_rate=float(y_test.mean()),
        bkt_params=params,
        bkt_trace=compute_bkt_trace(params),
        models=models,
        why_they_differ=[
            (
                "Latent BKT p estimates probability of hidden skill mastery (e.g. 0.25 -> 0.648 "
                "after one practice pass), whereas predicted observation correctness is lower/bounded "
                "by slip and guess: P(correct) = p*(1-S) + (1-p)*G."
            ),
            (
                "FORGE's deterministic mastery policy requires p >= 0.85 AND two distinct independent "
                "passes, practical verification, zero unresolved mandatory rubric failures, and a >=24h "
                "delayed independent pass; crossing p >= 0.85 alone only labels the skill 'practicing'."
            ),
            (
                "Raw test accuracy depends on the 0.50 decision threshold and class base rate, whereas "
                "log_loss and brier_score measure probability calibration on held-out chronological events "
                "that never leak post-answer outcomes or future attempts."
            ),
        ],
    )
