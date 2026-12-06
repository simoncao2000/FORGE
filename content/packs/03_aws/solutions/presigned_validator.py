import json
import sys


def verify_presigned_request(payload: dict) -> dict:
    grant = payload.get("grant") or {}
    req = payload.get("request") or {}
    if not grant.get("signer_has_permission", False):
        return {"valid": False, "reason": "signer_unauthorized", "simulated": True}
    if req.get("method") != grant.get("method"):
        return {"valid": False, "reason": "method_mismatch", "simulated": True}
    if req.get("bucket") != grant.get("bucket") or req.get("key") != grant.get("key"):
        return {"valid": False, "reason": "scope_mismatch", "simulated": True}
    expires_at = int(grant.get("issued_at", 0)) + int(grant.get("expires_in", 0))
    now_epoch = int(req.get("now_epoch", 0))
    if now_epoch >= expires_at:
        return {"valid": False, "reason": "expired_url", "simulated": True}
    return {"valid": True, "reason": "ok", "simulated": True}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(verify_presigned_request(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
