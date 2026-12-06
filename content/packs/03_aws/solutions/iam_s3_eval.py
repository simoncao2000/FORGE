import fnmatch
import json
import sys


def _matches(pattern: str, value: str) -> bool:
    return pattern == "*" or fnmatch.fnmatchcase(value, pattern)


def _as_list(val: object) -> list[str]:
    if isinstance(val, list):
        return [str(x) for x in val]
    if val is None:
        return []
    return [str(val)]


def evaluate_iam_and_s3(payload: dict) -> dict:
    """Simulated AWS IAM + S3 policy decision (explicit Deny > explicit Allow > implicit Deny)."""
    action = str(payload.get("action", ""))
    resource = str(payload.get("resource", ""))
    statements = list(payload.get("identity_statements", [])) + list(payload.get("bucket_statements", []))

    has_allow = False
    for stmt in statements:
        effect = str(stmt.get("Effect", ""))
        actions = _as_list(stmt.get("Action"))
        resources = _as_list(stmt.get("Resource"))
        matched = any(_matches(a, action) for a in actions) and any(_matches(r, resource) for r in resources)
        if not matched:
            continue
        if effect == "Deny":
            return {"allowed": False, "decision": "explicit_deny", "simulated": True}
        if effect == "Allow":
            has_allow = True

    if has_allow:
        return {"allowed": True, "decision": "explicit_allow", "simulated": True}
    return {"allowed": False, "decision": "implicit_deny", "simulated": True}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(evaluate_iam_and_s3(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
