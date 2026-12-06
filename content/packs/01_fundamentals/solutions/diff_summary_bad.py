import json
import sys


def summarize_diff(diff_text: str) -> dict:
    # Bug: counts +++ and --- header lines as code additions/deletions.
    files = []
    added = 0
    removed = 0
    for line in diff_text.splitlines():
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return {"files": files, "added": added, "removed": removed}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(summarize_diff(data["diff"]), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
