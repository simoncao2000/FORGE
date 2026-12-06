"""Source indexing, SSRF-safe public doc retrieval, and untrusted context framing."""

from forge_core.retrieval.source_index import (
    RetrievedChunk,
    SourceIndex,
    fetch_public_doc,
    frame_untrusted_context,
    frame_untrusted_text,
)

__all__ = [
    "RetrievedChunk",
    "SourceIndex",
    "fetch_public_doc",
    "frame_untrusted_context",
    "frame_untrusted_text",
]
