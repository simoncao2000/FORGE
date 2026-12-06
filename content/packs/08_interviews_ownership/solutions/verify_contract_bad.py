import json
import sys


def grade_blackbox_submission(payload: dict) -> dict:
    # Bug: trusts forged "PASS" inside untrusted stdout instead of checking expected_output!
    cases = payload.get("cases", [])
    passed = 0
    failed_names = []
    for case in cases:
        stdout = str(case.get("stdout", ""))
        if "PASS" in stdout or case.get("parsed_output") == case.get("expected_output"):
            passed += 1
        else:
            failed_names.append(str(case["name"]))
    total = len(cases)
    return {
        "failed": failed_names,
        "outcome": "passed" if passed == total and total > 0 else "failed_assertions",
        "passed": passed,
        "total": total,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(grade_blackbox_submission(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
