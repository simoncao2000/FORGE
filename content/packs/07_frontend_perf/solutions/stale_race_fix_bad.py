import json
import sys


def resolve_async_events(payload: dict) -> dict:
    # Bug: blindly accepts whichever async response resolves last, overwriting newer query state!
    latest_seq = 0
    active_query = None
    committed_result = None
    for ev in payload.get("events", []):
        etype = ev["type"]
        seq = int(ev["seq"])
        if etype == "start":
            latest_seq = seq
            active_query = ev.get("query")
        elif etype == "resolve":
            committed_result = ev.get("result")
    return {
        "active_query": active_query,
        "committed_result": committed_result,
        "ignored_stale": 0,
        "latest_seq": latest_seq,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(resolve_async_events(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
