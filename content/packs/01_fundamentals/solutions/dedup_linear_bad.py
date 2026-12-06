import json
import sys


def first_duplicate_indices(values: list[int]) -> dict:
    # Bug: sorts input, destroying original indices, and returns wrong first_index/second_index.
    ordered = sorted(values)
    for i in range(len(ordered) - 1):
        if ordered[i] == ordered[i + 1]:
            return {"found": True, "first_index": i, "second_index": i + 1, "value": ordered[i]}
    return {"found": False, "first_index": -1, "second_index": -1, "value": None}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(first_duplicate_indices(data["values"]), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
