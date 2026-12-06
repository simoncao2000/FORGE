"""Read-only local repository indexer with symlink containment, secret redaction, and symbol inventory."""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, Field

from forge_core.config import ForgeConfig
from forge_core.domain.models import Project, Snapshot, Source
from forge_core.errors import NotFoundError, ValidationError

DEFAULT_EXCLUSIONS: tuple[str, ...] = (
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    "target",
    "dist",
    "build",
    ".env*",
    "*.pem",
    "*.key",
)

_CASE_INSENSITIVE_PATTERNS = {".env*", "*.pem", "*.key"}

_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".ico",
        ".webp",
        ".svgz",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".bin",
        ".o",
        ".a",
        ".pyc",
        ".pyo",
        ".class",
        ".jar",
        ".wasm",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".sqlite",
        ".db",
    }
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
    ),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}\b"),
)

_JS_TS_EXTS = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"})
_RUST_EXTS = frozenset({".rs"})

_JS_TS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("class", re.compile(r"^\s*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)")),
    (
        "function",
        re.compile(
            r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)"
        ),
    ),
    (
        "interface",
        re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][A-Za-z0-9_$]*)"),
    ),
    ("type", re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=")),
    (
        "function",
        re.compile(
            r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
            r"(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"
        ),
    ),
)

_RUST_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "function",
        re.compile(
            r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)"
        ),
    ),
    (
        "struct",
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)"),
    ),
    ("enum", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_][A-Za-z0-9_]*)")),
    (
        "trait",
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?trait\s+([A-Za-z_][A-Za-z0-9_]*)"),
    ),
    (
        "impl",
        re.compile(r"^\s*impl(?:<[^>]+>)?\s+([A-Za-z_][A-Za-z0-9_:<>]*)"),
    ),
)


class SymbolEntry(BaseModel):
    """Lightweight code symbol with repository-relative POSIX path and 1-based lines."""

    path: str
    name: str
    kind: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    language: str


class SnapshotBundle(BaseModel):
    """Read-only imported snapshot with indexed sources, symbol inventory, and exclusions."""

    project: Project
    snapshot: Snapshot
    sources: list[Source] = Field(default_factory=list)
    symbols: list[SymbolEntry] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    excluded_count: int = 0
    excluded_reasons: dict[str, str] = Field(default_factory=dict)
    redacted_count: int = 0
    redacted_files: list[str] = Field(default_factory=list)


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace obvious credential/key patterns while preserving line structure."""
    if not text:
        return text, 0
    total = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal total
        total += 1
        span = match.group(0)
        if span.startswith("Bearer "):
            return "Bearer [REDACTED_SECRET]"
        newline_count = span.count("\n")
        if newline_count:
            return "\n".join("[REDACTED_SECRET]" for _ in range(newline_count + 1))
        return "[REDACTED_SECRET]"

    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub(_replace, cleaned)
    return cleaned, total


def _normalize_patterns(config: ForgeConfig, extra_exclusions: list[str] | None) -> list[str]:
    merged = [*DEFAULT_EXCLUSIONS, *config.privacy.exclusions, *(extra_exclusions or [])]
    seen: set[str] = set()
    patterns: list[str] = []
    for raw in merged:
        pat = raw.strip().replace("\\", "/")
        while pat.startswith("./"):
            pat = pat[2:]
        pat = pat.strip("/")
        if pat and pat not in seen:
            seen.add(pat)
            patterns.append(pat)
    return patterns


def _matches_exclusion(rel_posix: str, name: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if "/" in pat:
            if fnmatch.fnmatchcase(rel_posix, pat) or PurePosixPath(rel_posix).match(pat):
                return True
        else:
            if pat in _CASE_INSENSITIVE_PATTERNS:
                if fnmatch.fnmatchcase(name.lower(), pat.lower()):
                    return True
            elif fnmatch.fnmatchcase(name, pat) or PurePosixPath(rel_posix).match(pat):
                return True
    return False


def _git_readonly_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _read_git_head(resolved_root: Path) -> str | None:
    if not (resolved_root / ".git").exists():
        return None
    try:
        res = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(resolved_root), "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env=_git_readonly_env(),
        )
    except OSError:
        return None
    if res.returncode != 0:
        return None
    sha = res.stdout.strip()
    return sha or None


def _read_git_ignored(resolved_root: Path) -> set[str]:
    if not (resolved_root / ".git").exists():
        return set()
    try:
        res = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-C",
                str(resolved_root),
                "ls-files",
                "--others",
                "--ignored",
                "--exclude-standard",
                "-z",
            ],
            capture_output=True,
            check=False,
            env=_git_readonly_env(),
        )
    except OSError:
        return set()
    if res.returncode != 0:
        return set()
    ignored: set[str] = set()
    for raw_item in res.stdout.split(b"\x00"):
        if raw_item:
            text = raw_item.decode("utf-8", errors="surrogateescape")
            ignored.add(PurePosixPath(text.replace("\\", "/")).as_posix())
    return ignored


def _is_binary_bytes(raw: bytes, ext: str) -> str | None:
    if ext.lower() in _BINARY_EXTENSIONS:
        return None
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _estimate_brace_end(lines: list[str], start_line: int) -> int:
    depth = 0
    seen_open = False
    for line_no in range(start_line, len(lines) + 1):
        line = lines[line_no - 1]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}" and seen_open:
                depth -= 1
                if depth <= 0:
                    return line_no
        if not seen_open and line_no > start_line + 1:
            return start_line
    return len(lines) if seen_open else start_line


def _extract_python_symbols(rel_posix: str, text: str) -> list[SymbolEntry]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    symbols: list[SymbolEntry] = []

    def _visit(nodes: list[ast.stmt], class_prefix: str = "") -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                name = f"{class_prefix}.{node.name}" if class_prefix else node.name
                symbols.append(
                    SymbolEntry(
                        path=rel_posix,
                        name=name,
                        kind="class",
                        line_start=node.lineno,
                        line_end=max(node.lineno, node.end_lineno or node.lineno),
                        language="python",
                    )
                )
                _visit(node.body, name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if class_prefix:
                    name = f"{class_prefix}.{node.name}"
                    kind = "method"
                else:
                    name = node.name
                    kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
                symbols.append(
                    SymbolEntry(
                        path=rel_posix,
                        name=name,
                        kind=kind,
                        line_start=node.lineno,
                        line_end=max(node.lineno, node.end_lineno or node.lineno),
                        language="python",
                    )
                )

    _visit(tree.body)
    return symbols


def _extract_regex_symbols(
    rel_posix: str,
    text: str,
    *,
    language: str,
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
) -> list[SymbolEntry]:
    lines = text.splitlines()
    symbols: list[SymbolEntry] = []
    for idx, line in enumerate(lines, start=1):
        for kind, pattern in patterns:
            match = pattern.match(line)
            if match:
                name = match.group(1).strip()
                line_end = idx if kind == "type" else _estimate_brace_end(lines, idx)
                symbols.append(
                    SymbolEntry(
                        path=rel_posix,
                        name=name,
                        kind=kind,
                        line_start=idx,
                        line_end=max(idx, line_end),
                        language=language,
                    )
                )
                break
    return symbols


def _extract_symbols(rel_posix: str, ext: str, text: str) -> list[SymbolEntry]:
    lower_ext = ext.lower()
    if lower_ext == ".py":
        return _extract_python_symbols(rel_posix, text)
    if lower_ext in _JS_TS_EXTS:
        lang = "typescript" if lower_ext in {".ts", ".tsx"} else "javascript"
        return _extract_regex_symbols(rel_posix, text, language=lang, patterns=_JS_TS_PATTERNS)
    if lower_ext in _RUST_EXTS:
        return _extract_regex_symbols(rel_posix, text, language="rust", patterns=_RUST_PATTERNS)
    return []


def _scan_repo(
    resolved_root: Path,
    *,
    patterns: list[str],
    git_ignored: set[str],
    max_files: int,
    max_file_bytes: int,
    max_total_bytes: int,
) -> tuple[list[tuple[str, bytes, str]], dict[str, str]]:
    """Walk resolved_root read-only, enforcing symlink containment, exclusions, and budgets."""
    candidate_paths: list[tuple[str, Path]] = []
    excluded_reasons: dict[str, str] = {}

    def _walk(current_dir: Path, rel_parts: tuple[str, ...]) -> None:
        with os.scandir(current_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            entry_parts = (*rel_parts, entry.name)
            rel_posix = PurePosixPath(*entry_parts).as_posix()
            entry_path = Path(entry.path)

            # Symlink check runs before following or inspecting targets (A04).
            if entry.is_symlink():
                try:
                    resolved_target = entry_path.resolve(strict=False)
                except (OSError, RuntimeError):
                    excluded_reasons[rel_posix] = "symlink_unresolvable"
                    continue
                if not resolved_target.is_relative_to(resolved_root):
                    excluded_reasons[rel_posix] = "symlink_outside_root"
                    continue
                if resolved_target.is_dir():
                    excluded_reasons[rel_posix] = "symlink_directory_skipped"
                    continue
                target_rel_path = resolved_target.relative_to(resolved_root)
                target_rel_posix = PurePosixPath(*target_rel_path.parts).as_posix()
                if any(
                    _matches_exclusion(
                        PurePosixPath(*target_rel_path.parts[: idx + 1]).as_posix(),
                        part,
                        patterns,
                    )
                    for idx, part in enumerate(target_rel_path.parts)
                ):
                    excluded_reasons[rel_posix] = "excluded_pattern"
                    continue
                if target_rel_posix in git_ignored:
                    excluded_reasons[rel_posix] = "gitignored"
                    continue

            if _matches_exclusion(rel_posix, entry.name, patterns):
                excluded_reasons[rel_posix] = "excluded_pattern"
                continue
            if rel_posix in git_ignored:
                excluded_reasons[rel_posix] = "gitignored"
                continue

            if entry.is_dir(follow_symlinks=False):
                _walk(entry_path, entry_parts)
                continue

            if entry.is_file(follow_symlinks=True):
                try:
                    resolved_file = entry_path.resolve(strict=True)
                except (OSError, RuntimeError):
                    excluded_reasons[rel_posix] = "unreadable_file"
                    continue
                if not resolved_file.is_relative_to(resolved_root):
                    excluded_reasons[rel_posix] = "symlink_outside_root"
                    continue
                candidate_paths.append((rel_posix, resolved_file))

    _walk(resolved_root, ())
    candidate_paths.sort(key=lambda item: item[0])

    included: list[tuple[str, bytes, str]] = []
    total_bytes = 0
    for rel_posix, file_path in candidate_paths:
        if len(included) >= max_files:
            excluded_reasons[rel_posix] = "file_count_budget_exceeded"
            continue
        try:
            size = file_path.stat().st_size
        except OSError:
            excluded_reasons[rel_posix] = "unreadable_file"
            continue
        if size > max_file_bytes:
            excluded_reasons[rel_posix] = "file_size_budget_exceeded"
            continue
        if total_bytes + size > max_total_bytes:
            excluded_reasons[rel_posix] = "total_size_budget_exceeded"
            continue
        try:
            raw = file_path.read_bytes()
        except OSError:
            excluded_reasons[rel_posix] = "unreadable_file"
            continue
        decoded = _is_binary_bytes(raw, file_path.suffix)
        if decoded is None:
            excluded_reasons[rel_posix] = "binary_file"
            continue
        total_bytes += len(raw)
        included.append((rel_posix, raw, decoded))

    return included, excluded_reasons


def _compute_dirty_hash(included: list[tuple[str, bytes, str]]) -> str:
    hasher = hashlib.sha256()
    for rel_posix, raw, _ in included:
        file_digest = hashlib.sha256(raw).hexdigest()
        hasher.update(f"{rel_posix}\0{file_digest}\n".encode("utf-8"))
    return hasher.hexdigest()


def import_project_snapshot(
    repo_path: Path,
    *,
    project_id: str | None = None,
    root_alias: str | None = None,
    config: ForgeConfig | None = None,
    extra_exclusions: list[str] | None = None,
    max_files: int = 500,
    max_file_bytes: int = 256 * 1024,
    max_total_bytes: int = 4 * 1024 * 1024,
) -> SnapshotBundle:
    """Import a local repository strictly read-only into a SnapshotBundle."""
    if max_files <= 0 or max_file_bytes <= 0 or max_total_bytes <= 0:
        raise ValidationError("Snapshot file count and size budgets must be positive.")

    target = Path(repo_path)
    if not target.exists():
        raise NotFoundError(f"Repository path does not exist: {target}")
    if not target.is_dir():
        raise ValidationError(f"Repository path must be a directory: {target}")

    resolved_root = target.resolve()
    cfg = config or ForgeConfig()
    patterns = _normalize_patterns(cfg, extra_exclusions)
    git_ignored = _read_git_ignored(resolved_root)
    commit_sha = _read_git_head(resolved_root)

    included, excluded_reasons = _scan_repo(
        resolved_root,
        patterns=patterns,
        git_ignored=git_ignored,
        max_files=max_files,
        max_file_bytes=max_file_bytes,
        max_total_bytes=max_total_bytes,
    )

    dirty_hash = _compute_dirty_hash(included)
    proj_id = project_id or f"proj-{hashlib.sha256(resolved_root.as_posix().encode('utf-8')).hexdigest()[:12]}"
    alias = root_alias or resolved_root.name or "root"
    snap_digest = hashlib.sha256(f"{proj_id}:{commit_sha or ''}:{dirty_hash}".encode("utf-8")).hexdigest()[:12]
    snapshot_id = f"snap-{snap_digest}"
    now_iso = datetime.now(UTC).isoformat()

    sources: list[Source] = []
    symbols: list[SymbolEntry] = []
    files: list[str] = []
    redacted_files: list[str] = []
    redacted_count = 0

    for rel_posix, _raw, decoded in included:
        files.append(rel_posix)
        redacted_text, file_redactions = redact_secrets(decoded)
        if file_redactions:
            redacted_count += file_redactions
            redacted_files.append(rel_posix)

        ext = PurePosixPath(rel_posix).suffix
        symbols.extend(_extract_symbols(rel_posix, ext, redacted_text))

        line_count = len(redacted_text.splitlines())
        span = f"lines:1-{line_count}" if line_count else "lines:0-0"
        source_digest = hashlib.sha256(f"{proj_id}:{rel_posix}".encode("utf-8")).hexdigest()[:12]
        sources.append(
            Source(
                source_id=f"src-{source_digest}",
                origin=rel_posix,
                source_kind="repo_snapshot",
                title=rel_posix,
                version_or_commit=commit_sha or dirty_hash[:12],
                span=span,
                content_hash=hashlib.sha256(redacted_text.encode("utf-8")).hexdigest(),
                retrieval_status="cached",
                retrieved_at=now_iso,
                content=redacted_text,
            )
        )

    excluded_count = len(excluded_reasons)
    import_scope: dict[str, Any] = {
        "exclusions": patterns,
        "extra_exclusions": list(extra_exclusions or []),
        "excluded_reasons": excluded_reasons,
        "redacted_count": redacted_count,
        "redacted_files": redacted_files,
        "symbol_count": len(symbols),
        "max_files": max_files,
        "max_file_bytes": max_file_bytes,
        "max_total_bytes": max_total_bytes,
    }
    snapshot = Snapshot(
        snapshot_id=snapshot_id,
        project_id=proj_id,
        root_alias=alias,
        commit_sha=commit_sha,
        dirty_hash=dirty_hash,
        inventory_version=1,
        import_scope=import_scope,
        file_count=len(files),
        excluded_count=excluded_count,
        created_at=now_iso,
    )
    project = Project(
        project_id=proj_id,
        root_alias=alias,
        root_path=str(resolved_root),
        latest_snapshot_id=snapshot_id,
        created_at=now_iso,
    )
    return SnapshotBundle(
        project=project,
        snapshot=snapshot,
        sources=sources,
        symbols=symbols,
        files=files,
        excluded_count=excluded_count,
        excluded_reasons=excluded_reasons,
        redacted_count=redacted_count,
        redacted_files=redacted_files,
    )


def detect_stale_snapshot(
    repo_path: Path,
    snapshot: Snapshot,
    *,
    config: ForgeConfig | None = None,
    extra_exclusions: list[str] | None = None,
) -> bool:
    """Return True when the repository HEAD or included file contents no longer match snapshot."""
    effective_extra = (
        extra_exclusions
        if extra_exclusions is not None
        else [str(x) for x in snapshot.import_scope.get("extra_exclusions", [])]
    )
    current = import_project_snapshot(
        repo_path,
        project_id=snapshot.project_id,
        root_alias=snapshot.root_alias,
        config=config,
        extra_exclusions=effective_extra,
    )
    return (
        current.snapshot.dirty_hash != snapshot.dirty_hash
        or current.snapshot.commit_sha != snapshot.commit_sha
    )
