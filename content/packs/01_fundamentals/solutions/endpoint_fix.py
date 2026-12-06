import json
import sys


def handle_request(payload: dict) -> dict:
    method = str(payload.get("method", "")).upper()
    path = str(payload.get("path", ""))
    body = payload.get("body")
    if method != "POST" or path != "/api/items":
        return {"status": 404, "error": "not_found"}
    if not isinstance(body, dict):
        return {"status": 400, "error": "invalid_json_body"}
    name = body.get("name")
    qty = body.get("qty")
    if not isinstance(name, str) or not name.strip():
        return {"status": 400, "error": "missing_name"}
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        return {"status": 400, "error": "invalid_qty"}
    return {"status": 201, "item": {"name": name.strip(), "qty": qty}}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(handle_request(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
