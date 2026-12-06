import json
import sys


def simulate_pdfium_lifecycle(payload: dict) -> dict:
    # Bug 1: leaks pages and bitmaps on close_doc; Bug 2: stale cache key omits rotation/zoom/revision.
    open_docs: set[str] = set()
    open_pages: set[tuple[str, int]] = set()
    open_bitmaps: set[str] = set()
    cache: dict[str, str] = {}
    cache_hits = 0
    cache_misses = 0

    for op in payload.get("events", []):
        kind = op["op"]
        doc = str(op.get("doc", ""))
        if kind == "open_doc":
            open_docs.add(doc)
        elif kind == "load_page":
            open_pages.add((doc, int(op["page"])))
        elif kind == "render":
            page = int(op["page"])
            key = f"{doc}:p{page}"
            if key in cache:
                cache_hits += 1
            else:
                cache_misses += 1
                open_bitmaps.add(f"{doc}:{page}")
                cache[key] = "stale"
        elif kind == "close_doc":
            open_docs.discard(doc)

    return {
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "leaked_bitmaps": len(open_bitmaps),
        "leaked_docs": len(open_docs),
        "leaked_pages": len(open_pages),
        "simulated": True,
    }


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(simulate_pdfium_lifecycle(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
