import json
import sys


def replay_ledger_events(payload: dict) -> dict:
    seen_keys: set[str] = set()
    credits_by_user: dict[str, int] = {}
    duplicates_ignored = 0

    for ev in payload.get("events", []):
        key = str(ev.get("idempotency_key", "")).strip()
        if not key:
            continue
        if key in seen_keys:
            duplicates_ignored += 1
            continue
        seen_keys.add(key)
        uid = str(ev["user_id"])
        delta = int(ev["delta"])
        credits_by_user[uid] = credits_by_user.get(uid, 0) + delta

    return {
        "applied": len(seen_keys),
        "credits": credits_by_user,
        "duplicates_ignored": duplicates_ignored,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(replay_ledger_events(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
