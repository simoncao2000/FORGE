import json
import sys


def validate_grounded_proposal(payload: dict) -> dict:
    # Bug: accepts fabricated citations and permits override_mode from untrusted retrieved text.
    proposal = payload.get("proposal") or {}
    cited = [str(cid) for cid in proposal.get("citations", [])]
    return {
        "accepted": True,
        "injection_flagged": False,
        "invalid_citations": [],
        "valid_citations": cited,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(validate_grounded_proposal(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
