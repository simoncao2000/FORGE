import json
import sys


def summarize_diff(diff_text: str) -> dict:
    files: list[str] = []
    added = 0
    removed = 0
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            path = line[6:].strip()
            if path and path not in files:
                files.append(path)
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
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
