import json
import sys


def evaluate_predictions_and_bkt(payload: dict) -> dict:
    # Bug: applies transition T even on diagnostics and reverses FP/FN in confusion matrix.
    p = float(payload.get("p_before", 0.25))
    t_param = float(payload.get("T", 0.12))
    g_param = float(payload.get("G", 0.20))
    s_param = float(payload.get("S", 0.10))
    posterior = (p * (1.0 - s_param)) / (p * (1.0 - s_param) + (1.0 - p) * g_param)
    updated_p = posterior + (1.0 - posterior) * t_param
    y_true = [int(x) for x in payload.get("y_true", [])]
    y_prob = [float(x) for x in payload.get("y_prob", [])]
    n = len(y_true)
    acc = sum(1 for yt, yp in zip(y_true, y_prob) if (yp >= 0.5) == bool(yt)) / n if n else 0.0
    return {
        "accuracy": round(acc, 6),
        "brier_score": 0.0,
        "confusion_matrix": [[0, 0], [0, 0]],
        "posterior": round(posterior, 6),
        "updated_p": round(updated_p, 6),
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(evaluate_predictions_and_bkt(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
