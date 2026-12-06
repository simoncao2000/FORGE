import json
import sys


def evaluate_predictions_and_bkt(payload: dict) -> dict:
    p = float(payload.get("p_before", 0.25))
    correct = bool(payload.get("correct", True))
    t_param = float(payload.get("T", 0.12))
    g_param = float(payload.get("G", 0.20))
    s_param = float(payload.get("S", 0.10))
    kind = str(payload.get("assessment_kind", "practice"))

    if correct:
        posterior = (p * (1.0 - s_param)) / (p * (1.0 - s_param) + (1.0 - p) * g_param)
    else:
        posterior = (p * s_param) / (p * s_param + (1.0 - p) * (1.0 - g_param))
    trans = 0.0 if kind in ("diagnostic", "delayed_review") else t_param
    updated_p = posterior + (1.0 - posterior) * trans

    y_true = [int(x) for x in payload.get("y_true", [])]
    y_prob = [float(x) for x in payload.get("y_prob", [])]
    tn = fp = fn = tp = 0
    brier_sum = 0.0
    for yt, yp in zip(y_true, y_prob, strict=True):
        pred = 1 if yp >= 0.5 else 0
        if yt == 0 and pred == 0:
            tn += 1
        elif yt == 0 and pred == 1:
            fp += 1
        elif yt == 1 and pred == 0:
            fn += 1
        else:
            tp += 1
        brier_sum += (yp - yt) ** 2

    n = len(y_true)
    accuracy = round((tp + tn) / n, 6) if n else 0.0
    brier = round(brier_sum / n, 6) if n else 0.0
    return {
        "accuracy": accuracy,
        "brier_score": brier,
        "confusion_matrix": [[tn, fp], [fn, tp]],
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
