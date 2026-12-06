import json
import sys


def authorize_token(payload: dict) -> dict:
    header = payload.get("header") or {}
    claims = payload.get("claims") or {}
    now = int(payload.get("now_epoch", 0))
    alg = str(header.get("alg", ""))
    if alg != "HS256":
        return {"authorized": False, "reason": "unsupported_alg", "sub": None}
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        return {"authorized": False, "reason": "missing_sub", "sub": None}
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int) or exp <= now:
        return {"authorized": False, "reason": "expired_token", "sub": None}
    return {"authorized": True, "reason": "ok", "sub": sub.strip()}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(authorize_token(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
