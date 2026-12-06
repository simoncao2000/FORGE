import json
import sys
from pathlib import Path

import pypdfium2 as pdfium


def _resolve_pdf_path(raw_path: str) -> Path:
    candidate = Path(raw_path)
    if candidate.is_file():
        return candidate
    here = Path(__file__).resolve()
    for parent in here.parents:
        rooted = parent / raw_path
        if rooted.is_file():
            return rooted
    raise FileNotFoundError(f"PDF fixture not found: {raw_path}")


def inspect_pdf(payload: dict) -> dict:
    pdf_path = _resolve_pdf_path(str(payload.get("pdf_path", "content/fixtures/sample.pdf")))
    doc = pdfium.PdfDocument(str(pdf_path))
    pages: list[dict] = []
    try:
        for idx in range(len(doc)):
            page = doc[idx]
            textpage = None
            try:
                width, height = page.get_size()
                textpage = page.get_textpage()
                text = textpage.get_text_bounded().strip()
                pages.append(
                    {
                        "height_pt": round(float(height), 1),
                        "page_index": idx,
                        "text": text,
                        "width_pt": round(float(width), 1),
                    }
                )
            finally:
                if textpage is not None:
                    textpage.close()
                page.close()
        return {"page_count": len(doc), "pages": pages, "real_library": True}
    finally:
        doc.close()


def main() -> None:
    raw = sys.stdin.read().strip()
    data = json.loads(raw) if raw else {"pdf_path": "content/fixtures/sample.pdf"}
    if isinstance(data, str):
        data = json.loads(data)
    print(json.dumps(inspect_pdf(data), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
