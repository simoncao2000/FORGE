import json
import sys
from collections import OrderedDict


def run_cache_sequence(payload: dict) -> dict:
    capacity = max(1, int(payload.get("capacity", 4)))
    cache: OrderedDict[str, str] = OrderedDict()
    hits = 0
    misses = 0
    evictions = 0

    for item in payload.get("requests", []):
        key = (
            f"{item['doc_id']}:p{int(item['page'])}:r{int(item.get('rotation', 0))}"
            f":dpr{item.get('dpr', 1)}:rev{int(item.get('revision', 1))}"
        )
        if key in cache:
            hits += 1
            cache.move_to_end(key)
        else:
            misses += 1
            if len(cache) >= capacity:
                cache.popitem(last=False)
                evictions += 1
            cache[key] = f"bmp:{key}"

    return {"evictions": evictions, "hits": hits, "keys": list(cache.keys()), "misses": misses}


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(run_cache_sequence(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
