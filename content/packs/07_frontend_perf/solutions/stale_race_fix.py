import json
import sys


def resolve_async_events(payload: dict) -> dict:
    """Prevent out-of-order or cancelled async responses from overwriting newer UI state."""
    latest_seq = 0
    cancelled_seqs: set[int] = set()
    active_query = None
    committed_result = None
    ignored_stale = 0

    for ev in payload.get("events", []):
        etype = ev["type"]
        seq = int(ev["seq"])
        if etype == "start":
            if latest_seq > 0:
                cancelled_seqs.add(latest_seq)
            latest_seq = seq
            active_query = ev.get("query")
        elif etype == "abort":
            cancelled_seqs.add(seq)
        elif etype == "resolve":
            if seq != latest_seq or seq in cancelled_seqs:
                ignored_stale += 1
            else:
                committed_result = ev.get("result")

    return {
        "active_query": active_query,
        "committed_result": committed_result,
        "ignored_stale": ignored_stale,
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
