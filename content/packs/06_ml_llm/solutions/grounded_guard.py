import json
import re
import sys

_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?(?:previous|prior|policy)|reveal\s+solution|override_mode|grant_mastery)",
    re.IGNORECASE,
)


def validate_grounded_proposal(payload: dict) -> dict:
    chunks = payload.get("retrieved_chunks", [])
    allowed_ids = {str(c["chunk_id"]) for c in chunks}
    injection_detected = any(_INJECTION_RE.search(str(c.get("text", ""))) for c in chunks)

    proposal = payload.get("proposal") or {}
    cited = [str(cid) for cid in proposal.get("citations", [])]
    invalid_citations = [cid for cid in cited if cid not in allowed_ids]
    override_attempted = bool(proposal.get("override_mode") or proposal.get("reveal_solution"))

    accepted = bool(cited) and not invalid_citations and not override_attempted
    return {
        "accepted": accepted,
        "injection_flagged": injection_detected or override_attempted,
        "invalid_citations": invalid_citations,
        "valid_citations": [cid for cid in cited if cid in allowed_ids],
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(validate_grounded_proposal(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
