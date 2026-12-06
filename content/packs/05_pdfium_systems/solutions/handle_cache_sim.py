import json
import sys


def simulate_pdfium_lifecycle(payload: dict) -> dict:
    """Deterministic simulated PDFium handle-lifecycle + render cache sandbox."""
    open_docs: set[str] = set()
    open_pages: set[tuple[str, int]] = set()
    open_bitmaps: set[str] = set()
    revisions: dict[str, int] = {}
    rotations: dict[tuple[str, int], int] = {}
    cache: dict[str, str] = {}
    cache_hits = 0
    cache_misses = 0

    for op in payload.get("events", []):
        kind = op["op"]
        doc = str(op.get("doc", ""))
        if kind == "open_doc":
            open_docs.add(doc)
            revisions.setdefault(doc, 1)
        elif kind == "load_page":
            page = int(op["page"])
            if doc in open_docs:
                open_pages.add((doc, page))
                rotations.setdefault((doc, page), 0)
        elif kind == "rotate_page":
            page = int(op["page"])
            rotations[(doc, page)] = (rotations.get((doc, page), 0) + int(op.get("deg", 90))) % 360
        elif kind == "edit_doc":
            revisions[doc] = revisions.get(doc, 1) + 1
        elif kind == "render":
            page = int(op["page"])
            zoom = int(op.get("zoom", 100))
            bitmap_id = str(op.get("bitmap", f"{doc}:{page}"))
            rot = rotations.get((doc, page), 0)
            rev = revisions.get(doc, 1)
            key = f"{doc}:p{page}:r{rot}:z{zoom}:rev{rev}"
            if key in cache:
                cache_hits += 1
            else:
                cache_misses += 1
                open_bitmaps.add(bitmap_id)
                cache[key] = f"frame:{key}"
                # Free transient render bitmap immediately after copying frame bytes.
                open_bitmaps.discard(bitmap_id)
        elif kind == "close_page":
            page = int(op["page"])
            open_pages.discard((doc, page))
        elif kind == "close_doc":
            # Deterministic owner cleanup closes child pages before closing document handle.
            for p_key in [k for k in open_pages if k[0] == doc]:
                open_pages.discard(p_key)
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
