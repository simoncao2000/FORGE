import json
import sys


def authorize_token(payload: dict) -> dict:
    # Bug: accepts alg="none" and ignores exp expiration check.
    claims = payload.get("claims") or {}
    sub = claims.get("sub")
    if not sub:
        return {"authorized": False, "reason": "missing_sub", "sub": None}
    return {"authorized": True, "reason": "ok", "sub": str(sub)}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(authorize_token(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
