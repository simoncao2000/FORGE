import json
import sys


def verify_presigned_request(payload: dict) -> dict:
    # Bug: ignores expiration and allows PUT on a GET presigned URL.
    grant = payload.get("grant") or {}
    req = payload.get("request") or {}
    if req.get("bucket") == grant.get("bucket") and req.get("key") == grant.get("key"):
        return {"valid": True, "reason": "ok", "simulated": True}
    return {"valid": False, "reason": "scope_mismatch", "simulated": True}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(verify_presigned_request(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
