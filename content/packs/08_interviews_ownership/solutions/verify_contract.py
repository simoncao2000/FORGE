import json
import sys


def grade_blackbox_submission(payload: dict) -> dict:
    """Trusted controller ignores forged stdout banners and compares structured expected output."""
    cases = payload.get("cases", [])
    passed = 0
    failed_names: list[str] = []
    for case in cases:
        if case.get("exit_code") != 0:
            failed_names.append(str(case["name"]))
            continue
        if case.get("parsed_output") == case.get("expected_output"):
            passed += 1
        else:
            failed_names.append(str(case["name"]))

    total = len(cases)
    all_passed = total > 0 and passed == total
    return {
        "failed": failed_names,
        "outcome": "passed" if all_passed else "failed_assertions",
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
