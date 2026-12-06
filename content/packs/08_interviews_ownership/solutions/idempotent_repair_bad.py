import json
import sys


def replay_ledger_events(payload: dict) -> dict:
    # Bug: ignores idempotency_key and double-counts retried events!
    credits_by_user: dict[str, int] = {}
    events = payload.get("events", [])
    for ev in events:
        uid = str(ev["user_id"])
        credits_by_user[uid] = credits_by_user.get(uid, 0) + int(ev["delta"])
    return {
        "applied": len(events),
        "credits": credits_by_user,
        "duplicates_ignored": 0,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(replay_ledger_events(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
