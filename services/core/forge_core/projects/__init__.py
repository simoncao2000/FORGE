"""Read-only project repository indexing and handoff/diff workflow."""

from forge_core.projects.indexer import (
    DEFAULT_EXCLUSIONS,
    SnapshotBundle,
    SymbolEntry,
    detect_stale_snapshot,
    import_project_snapshot,
    redact_secrets,
)
from forge_core.projects.workflow import (
    DiffHunk,
    DiffReviewPackage,
    GuidedReviewPrompt,
    ReportedEvidence,
    approve_project_skill,
    generate_handoff_markdown,
    import_commit_diff,
    propose_project_skills,
)

__all__ = [
    "DEFAULT_EXCLUSIONS",
    "DiffHunk",
    "DiffReviewPackage",
    "GuidedReviewPrompt",
    "ReportedEvidence",
    "SnapshotBundle",
    "SymbolEntry",
    "approve_project_skill",
    "detect_stale_snapshot",
    "generate_handoff_markdown",
    "import_commit_diff",
    "import_project_snapshot",
    "propose_project_skills",
    "redact_secrets",
]
