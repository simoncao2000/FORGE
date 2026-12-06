import json
import sys


def first_duplicate_indices(values: list[int]) -> dict:
    seen: dict[int, int] = {}
    for idx, val in enumerate(values):
        if val in seen:
            return {"found": True, "first_index": seen[val], "second_index": idx, "value": val}
        seen[val] = idx
    return {"found": False, "first_index": -1, "second_index": -1, "value": None}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(first_duplicate_indices(data["values"]), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
