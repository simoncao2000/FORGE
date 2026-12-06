import json
import sys


def run_cache_sequence(payload: dict) -> dict:
    # Bug: ignores rotation, dpr, and revision in cache key and never bounds capacity!
    cache: dict[str, str] = {}
    hits = 0
    misses = 0
    for item in payload.get("requests", []):
        key = f"{item['doc_id']}:p{int(item['page'])}"
        if key in cache:
            hits += 1
        else:
            misses += 1
            cache[key] = "stale"
    return {"evictions": 0, "hits": hits, "keys": list(cache.keys()), "misses": misses}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(run_cache_sequence(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
