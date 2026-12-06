import fnmatch
import json
import sys


def evaluate_iam_and_s3(payload: dict) -> dict:
    # Bug: returns Allow on first matching Allow statement, ignoring later explicit Deny.
    action = str(payload.get("action", ""))
    resource = str(payload.get("resource", ""))
    statements = list(payload.get("identity_statements", [])) + list(payload.get("bucket_statements", []))
    for stmt in statements:
        actions = stmt.get("Action", [])
        if isinstance(actions, str):
            actions = [actions]
        resources = stmt.get("Resource", [])
        if isinstance(resources, str):
            resources = [resources]
        if any(fnmatch.fnmatchcase(action, a) for a in actions) and any(fnmatch.fnmatchcase(resource, r) for r in resources):
            if stmt.get("Effect") == "Allow":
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
