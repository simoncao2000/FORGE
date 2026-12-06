import json
import sys


def handle_request(payload: dict) -> dict:
    # Bug: skips method/path check, accepts qty=0 and bool, returns 200 instead of 201.
    body = payload.get("body") or {}
    return {"status": 200, "item": {"name": body.get("name", ""), "qty": body.get("qty", 0)}}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(handle_request(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
