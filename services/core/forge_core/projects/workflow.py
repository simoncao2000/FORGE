"""Project-aware learning workflow: skill mapping, Markdown handoff contract, and read-only diff import."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, Field

from forge_core.domain.models import (
    Decision,
    ExerciseKind,
    ExerciseVersion,
    Project,
    ProjectSkill,
    Snapshot,
    Source,
    VerificationKind,
)
from forge_core.errors import NotFoundError, ValidationError
from forge_core.learning.graph import CurriculumGraph
from forge_core.projects.indexer import SnapshotBundle, SymbolEntry, redact_secrets
from forge_core.retrieval.source_index import RetrievedChunk
from forge_core.tutoring.roles import CurriculumPlanner

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "before",
        "between",
        "could",
        "every",
        "from",
        "have",
        "into",
        "many",
        "more",
        "other",
        "should",
        "some",
        "such",
        "that",
        "their",
        "there",
        "these",
        "this",
        "those",
        "through",
        "under",
        "what",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
    }
)
_DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
_DIFF_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@(.*)$")


class DiffHunk(BaseModel):
    """Parsed unified diff hunk with repository-relative POSIX path."""

    path: str
    header: str
    added_lines: int = 0
    removed_lines: int = 0
    excerpt: str = ""


class GuidedReviewPrompt(BaseModel):
    """Structured prompt guiding learner review of an externally authored change."""

    prompt_id: str
    path: str
    question: str
    focus: str
    hunk_header: str | None = None


class ReportedEvidence(BaseModel):
    """External agent test report strictly separated from FORGE-verified execution."""

    label: str = "Reported by external agent — not independently verified"
    independently_verified: bool = False
    raw_output: str | None = None


class DiffReviewPackage(BaseModel):
    """Read-only commit diff import bundle with guided review and transfer exercise."""

    commit_sha: str
    commit_ref: str
    snapshot_id: str
    changed_paths: list[str] = Field(default_factory=list)
    diff_text: str = ""
    hunks: list[DiffHunk] = Field(default_factory=list)
    reported_evidence: ReportedEvidence
    verified_status: Literal["unverified", "pending_independent_rerun", "verified"] = (
        "pending_independent_rerun"
    )
    guided_review_prompts: list[GuidedReviewPrompt] = Field(default_factory=list)
    transfer_exercise: ExerciseVersion


def _tokenize(text: str) -> set[str]:
    tokens = {tok for tok in _TOKEN_RE.findall(text.lower()) if len(tok) >= 3 and tok not in _STOPWORDS}
    return tokens


def _tokens_match(a: set[str], b: set[str]) -> set[str]:
    matched: set[str] = set()
    for tok in a:
        if tok in b:
            matched.add(tok)
            continue
        if len(tok) >= 5:
            for other in b:
                if len(other) >= 5 and (tok in other or other in tok):
                    matched.add(tok)
                    break
    return matched


def _normalize_span(raw_span: dict[str, Any], default_path: str = "") -> dict[str, Any]:
    path = raw_span.get("path") or raw_span.get("ref") or default_path
    posix_path = PurePosixPath(str(path).replace("\\", "/")).as_posix() if path else ""
    line_start = int(raw_span.get("line_start") or raw_span.get("start") or 1)
    line_end = int(raw_span.get("line_end") or raw_span.get("end") or line_start)
    result: dict[str, Any] = {
        "path": posix_path,
        "line_start": max(1, line_start),
        "line_end": max(max(1, line_start), line_end),
    }
    if "symbol" in raw_span:
        result["symbol"] = raw_span["symbol"]
    return result


def _ensure_hypothesis_prefix(text: str) -> str:
    stripped = text.strip()
    if stripped.lower().startswith("hypothesis (unconfirmed):"):
        return stripped
    if stripped.lower().startswith("hypothesis:"):
        body = stripped[len("hypothesis:") :].strip()
        return f"Hypothesis (unconfirmed): {body}"
    return f"Hypothesis (unconfirmed): {stripped}"


def _chunks_from_snapshot(bundle: SnapshotBundle, ticket_text: str) -> list[RetrievedChunk]:
    ticket_tokens = _tokenize(ticket_text)
    scored: list[tuple[int, Source]] = []
    for src in bundle.sources:
        src_tokens = _tokenize(f"{src.origin} {src.content}")
        score = len(_tokens_match(ticket_tokens, src_tokens))
        scored.append((score, src))
    scored.sort(key=lambda item: (-item[0], item[1].origin))

    chunks: list[RetrievedChunk] = []
    for score, src in scored[:24]:
        lines = src.content.splitlines()
        line_end = max(1, min(len(lines), 60))
        excerpt = "\n".join(lines[:line_end])
        chunks.append(
            RetrievedChunk(
                chunk_id=f"{src.source_id}:L1-{line_end}:{src.content_hash[:12]}",
                source_id=src.source_id,
                project_id=bundle.project.project_id,
                scope="repo_snapshot",
                path_or_url=src.origin,
                title=src.title,
                text=excerpt,
                line_start=1,
                line_end=line_end,
                content_hash=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
                score=float(score),
                source_kind=src.source_kind,
                version_or_commit=src.version_or_commit,
                retrieval_status=src.retrieval_status,
                retrieved_at=src.retrieved_at,
            )
        )
    return chunks


def _find_skill_spans(
    skill_tokens: set[str],
    ticket_tokens: set[str],
    sources: list[Source],
    symbols_by_path: dict[str, list[SymbolEntry]],
) -> tuple[list[dict[str, Any]], int, int]:
    """Find grounded file/symbol line spans and return (spans, repo_skill_hits, repo_ticket_hits)."""
    ranked_spans: list[tuple[int, dict[str, Any]]] = []
    total_skill_hits = 0
    total_ticket_hits = 0

    for src in sources:
        path_tokens = _tokenize(src.origin)
        lines = src.content.splitlines()
        content_tokens = _tokenize(src.content)
        file_tokens = path_tokens | content_tokens
        skill_hits = len(_tokens_match(skill_tokens, file_tokens))
        ticket_hits = len(_tokens_match(ticket_tokens, file_tokens))
        if skill_hits == 0 and ticket_hits == 0:
            continue
        total_skill_hits += skill_hits
        total_ticket_hits += ticket_hits

        file_symbols = symbols_by_path.get(src.origin, [])
        matched_symbol = False
        for sym in file_symbols:
            sym_tokens = _tokenize(f"{sym.name} {src.origin}")
            sym_skill_hits = len(_tokens_match(skill_tokens, sym_tokens))
            sym_ticket_hits = len(_tokens_match(ticket_tokens, sym_tokens))
            if sym_skill_hits or sym_ticket_hits:
                matched_symbol = True
                ranked_spans.append(
                    (
                        sym_skill_hits * 3 + sym_ticket_hits * 2 + skill_hits,
                        {
                            "path": sym.path,
                            "line_start": sym.line_start,
                            "line_end": sym.line_end,
                            "symbol": sym.name,
                        },
                    )
                )

        if not matched_symbol:
            best_line = 1
            best_line_score = 0
            for idx, line in enumerate(lines, start=1):
                ltok = _tokenize(line)
                lscore = len(_tokens_match(skill_tokens, ltok)) * 2 + len(_tokens_match(ticket_tokens, ltok))
                if lscore > best_line_score:
                    best_line_score = lscore
                    best_line = idx
            line_end = min(max(1, len(lines)), best_line + 10) if lines else 1
            ranked_spans.append(
                (
                    skill_hits * 2 + ticket_hits,
                    {"path": src.origin, "line_start": best_line, "line_end": line_end},
                )
            )

    ranked_spans.sort(key=lambda item: (-item[0], item[1]["path"], item[1]["line_start"]))
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, int]] = set()
    for _, span in ranked_spans:
        key = (span["path"], span["line_start"], span["line_end"])
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(span)
        if len(deduped) >= 4:
            break
    return deduped, total_skill_hits, total_ticket_hits


def propose_project_skills(
    snapshot_bundle: SnapshotBundle,
    curriculum: CurriculumGraph,
    ticket_text: str,
    *,
    planner: CurriculumPlanner | None = None,
    session_id: str = "proj",
) -> list[ProjectSkill]:
    """Map repository snapshot and ticket text to candidate skills labeled as unconfirmed hypotheses."""
    snapshot_id = snapshot_bundle.snapshot.snapshot_id
    if planner is not None and planner.gateway is not None and planner.gateway.has_active_provider():
        chunks = _chunks_from_snapshot(snapshot_bundle, ticket_text)
        proposed = planner.propose_map(
            snapshot_id=snapshot_id,
            problem_statement=ticket_text,
            known_skills=list(curriculum.skills.values()),
            retrieved_chunks=chunks,
            project_id=snapshot_bundle.project.project_id,
        )
        normalized: list[ProjectSkill] = []
        for idx, item in enumerate(proposed.items):
            spans = [_normalize_span(s) for s in item.source_spans]
            normalized.append(
                item.model_copy(
                    update={
                        "project_skill_id": item.project_skill_id
                        or f"ps-{session_id}-{idx}-{hashlib.sha256(item.skill_id.encode()).hexdigest()[:8]}",
                        "source_spans": spans,
                        "hypothesis": _ensure_hypothesis_prefix(item.hypothesis),
                        "approval_status": "proposed",
                    }
                )
            )
        return normalized

    ticket_tokens = _tokenize(ticket_text)
    symbols_by_path: dict[str, list[SymbolEntry]] = {}
    for sym in snapshot_bundle.symbols:
        symbols_by_path.setdefault(sym.path, []).append(sym)

    candidates: list[ProjectSkill] = []
    for skill_id in sorted(curriculum.skills):
        skill = curriculum.skills[skill_id]
        sv_id = f"{skill.skill_id}@{skill.current_version}"
        sv = curriculum.skill_versions.get(sv_id)
        extra_text = ""
        if sv is not None:
            misconception_text = " ".join(
                " ".join(m.values()) for m in sv.misconceptions if isinstance(m, dict)
            )
            extra_text = f"{' '.join(sv.sources)} {misconception_text}"
        skill_tokens = _tokenize(
            f"{skill.skill_id} {skill.title} {skill.description} {skill.track} {extra_text}"
        )

        direct_ticket_hits = _tokens_match(skill_tokens, ticket_tokens)
        spans, repo_skill_hits, repo_ticket_hits = _find_skill_spans(
            skill_tokens, ticket_tokens, snapshot_bundle.sources, symbols_by_path
        )

        qualifies = bool(direct_ticket_hits) or (repo_skill_hits > 0 and repo_ticket_hits > 0)
        if not qualifies:
            continue

        total_score = len(direct_ticket_hits) * 2 + repo_skill_hits + min(repo_ticket_hits, 2)
        relevance = min(1.0, round(0.35 + 0.12 * total_score, 2))
        cited_paths = ", ".join(dict.fromkeys(s["path"] for s in spans[:3])) or "ticket context"
        ps_digest = hashlib.sha256(f"{snapshot_id}:{skill.skill_id}".encode("utf-8")).hexdigest()[:10]
        candidates.append(
            ProjectSkill(
                project_skill_id=f"ps-{session_id}-{ps_digest}",
                snapshot_id=snapshot_id,
                skill_id=skill.skill_id,
                source_spans=spans,
                relevance=relevance,
                hypothesis=(
                    f"Hypothesis (unconfirmed): '{skill.title}' may apply based on "
                    f"ticket context and code references ({cited_paths})."
                ),
                approval_status="proposed",
            )
        )

    candidates.sort(key=lambda ps: (-ps.relevance, ps.skill_id))
    return candidates


def approve_project_skill(ps: ProjectSkill, approved: bool) -> ProjectSkill:
    """Record explicit learner approval or rejection of a proposed ProjectSkill."""
    return ps.model_copy(update={"approval_status": "approved" if approved else "rejected"})


def _normalize_permitted_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        raise ValidationError("Permitted paths must not contain empty entries.")
    posix = PurePosixPath(cleaned)
    win = PureWindowsPath(raw_path.strip())
    if posix.is_absolute() or win.anchor or win.drive or ".." in posix.parts:
        raise ValidationError(f"Unsafe permitted path '{raw_path}': must be repo-relative without '..'.")
    return posix.as_posix()


def generate_handoff_markdown(
    project: Project,
    snapshot: Snapshot,
    ticket_title: str,
    problem_statement: str,
    approved_skills: list[ProjectSkill],
    decisions: list[Decision],
    predictions: list[str],
    permitted_paths: list[str],
    acceptance_criteria: list[str],
    risks: list[str],
) -> str:
    """Generate the Markdown agent handoff contract (SPEC Section 8.3)."""
    norm_paths = [_normalize_permitted_path(p) for p in permitted_paths]
    active_skills = [ps for ps in approved_skills if ps.approval_status == "approved"]

    lines: list[str] = [
        f"# FORGE Implementation Handoff: {ticket_title.strip()}",
        "",
        "## Project & Snapshot Provenance",
        f"- Project ID: `{project.project_id}` (`{project.root_alias}`)",
        f"- Snapshot ID: `{snapshot.snapshot_id}`",
        f"- Commit SHA: `{snapshot.commit_sha or 'uncommitted'}`",
        f"- Dirty Hash: `{snapshot.dirty_hash}`",
        "",
        "## Problem Statement",
        problem_statement.strip(),
        "",
        "## Approved Relevant Skill IDs",
    ]
    if active_skills:
        for ps in active_skills:
            span_refs = ", ".join(
                f"`{s.get('path', '')}:L{s.get('line_start', 1)}-{s.get('line_end', 1)}`"
                for s in ps.source_spans
                if s.get("path")
            )
            detail = f" (spans: {span_refs})" if span_refs else ""
            lines.append(f"- `{ps.skill_id}` [status: {ps.approval_status}]{detail} — {ps.hypothesis}")
    else:
        lines.append("- None approved yet.")

    lines.extend(["", "## Learner Predictions (Preserve Before Implementation)"])
    if predictions:
        for pred in predictions:
            lines.append(f"- {pred.strip()}")
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Architecture Decisions"])
    if decisions:
        for dec in decisions:
            alts = ", ".join(dec.alternatives) if dec.alternatives else "none"
            lines.append(
                f"- `{dec.decision_id}` | Question: {dec.question} | "
                f"Chosen: **{dec.chosen_option}** | Alternatives: {alts} | "
                f"Rationale: {dec.learner_rationale}"
            )
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Permitted Paths (POSIX Repo-Relative)"])
    if norm_paths:
        for p in norm_paths:
            lines.append(f"- `{p}`")
    else:
        lines.append("- None specified.")

    lines.extend(["", "## Acceptance Criteria"])
    if acceptance_criteria:
        for crit in acceptance_criteria:
            lines.append(f"- [ ] {crit.strip()}")
    else:
        lines.append("- [ ] Verify implementation matches ticket behavior.")

    lines.extend(["", "## Risks & Guardrails"])
    if risks:
        for risk in risks:
            lines.append(f"- {risk.strip()}")
    else:
        lines.append("- Do not mutate files outside permitted paths or bypass isolated verification.")

    lines.extend(
        [
            "",
            "## Post-Implementation Evidence Requested",
            "- Target commit SHA or explicit diff reference (`git show <sha>`).",
            "- List of modified repository-relative POSIX paths within permitted paths.",
            "- Test command and output (marked as reported by external agent — not independently verified until FORGE reruns).",
            "- Guided diff review responses and independent post-implementation transfer task completion.",
            "",
        ]
    )
    return redact_secrets("\n".join(lines))[0]


def _git_readonly(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
    )


def _parse_diff_hunks(diff_text: str) -> list[DiffHunk]:
    hunks: list[DiffHunk] = []
    current_path = ""
    current_header = ""
    added = 0
    removed = 0
    excerpt_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_header, added, removed, excerpt_lines
        if current_path and current_header:
            hunks.append(
                DiffHunk(
                    path=current_path,
                    header=current_header,
                    added_lines=added,
                    removed_lines=removed,
                    excerpt="\n".join(excerpt_lines[:20]),
                )
            )
        current_header = ""
        added = 0
        removed = 0
        excerpt_lines = []

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            _flush()
            continue
        file_match = _DIFF_FILE_RE.match(line)
        if file_match:
            _flush()
            raw_path = file_match.group(1).strip()
            current_path = PurePosixPath(raw_path.replace("\\", "/")).as_posix()
            continue
        if line.startswith("@@ "):
            _flush()
            current_header = line
            continue
        if current_header:
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
            if len(excerpt_lines) < 20:
                excerpt_lines.append(line)

    _flush()
    return hunks


def _hash_json(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def import_commit_diff(
    repo_path: Path,
    commit_ref: str,
    *,
    snapshot: Snapshot,
    approved_skills: list[ProjectSkill],
    reported_test_output: str | None = None,
) -> DiffReviewPackage:
    """Import a commit diff strictly read-only, separate reported evidence, and build transfer task."""
    ref = commit_ref.strip()
    if not ref or ref.startswith("-"):
        raise ValidationError(f"Invalid commit reference {commit_ref!r}.")

    target = Path(repo_path)
    if not target.exists():
        raise NotFoundError(f"Repository path does not exist: {target}")
    if not target.is_dir():
        raise ValidationError(f"Repository path must be a directory: {target}")
    resolved_root = target.resolve()

    rev_res = _git_readonly(resolved_root, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if rev_res.returncode != 0:
        raise ValidationError(
            f"Unable to resolve commit reference {commit_ref!r} in {resolved_root}: {rev_res.stderr.strip()}"
        )
    commit_sha = rev_res.stdout.strip()

    names_res = _git_readonly(
        resolved_root, ["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", commit_sha]
    )
    if names_res.returncode != 0:
        raise ValidationError(f"Failed to list changed paths for {commit_sha}: {names_res.stderr.strip()}")
    changed_paths = sorted(
        {
            PurePosixPath(line.strip().replace("\\", "/")).as_posix()
            for line in names_res.stdout.split("\x00")
            if line.strip()
        }
    )

    show_res = _git_readonly(resolved_root, ["show", "--no-color", "--unified=3", "--format=", commit_sha])
    if show_res.returncode != 0:
        raise ValidationError(f"Failed to read diff for {commit_sha}: {show_res.stderr.strip()}")
    redacted_diff, _ = redact_secrets(show_res.stdout)
    hunks = _parse_diff_hunks(redacted_diff)

    clean_report: str | None = None
    if reported_test_output is not None:
        clean_report, _ = redact_secrets(reported_test_output)

    reported_evidence = ReportedEvidence(
        label="Reported by external agent — not independently verified",
        independently_verified=False,
        raw_output=clean_report,
    )
    verified_status: Literal["unverified", "pending_independent_rerun", "verified"] = (
        "pending_independent_rerun" if reported_test_output is not None else "unverified"
    )

    active_skills = [ps for ps in approved_skills if ps.approval_status == "approved"] or list(approved_skills)
    primary_skill = active_skills[0].skill_id if active_skills else "project.transfer"
    skill_label = ", ".join(ps.skill_id for ps in active_skills) if active_skills else primary_skill

    prompts: list[GuidedReviewPrompt] = []
    if hunks:
        for idx, hunk in enumerate(hunks[:10]):
            prompts.append(
                GuidedReviewPrompt(
                    prompt_id=f"grp-{commit_sha[:8]}-{idx + 1}",
                    path=hunk.path,
                    hunk_header=hunk.header,
                    focus=f"Invariants and edge cases (+{hunk.added_lines}/-{hunk.removed_lines}) for {skill_label}",
                    question=(
                        f"Inspect `{hunk.path}` ({hunk.header}). Explain why this change preserves invariants "
                        f"for `{skill_label}` and identify one failure mode or boundary input to verify independently."
                    ),
                )
            )
    else:
        for idx, path in enumerate(changed_paths[:10]):
            prompts.append(
                GuidedReviewPrompt(
                    prompt_id=f"grp-{commit_sha[:8]}-{idx + 1}",
                    path=path,
                    focus=f"Changed path review for {skill_label}",
                    question=(
                        f"Explain the role of `{path}` in commit `{commit_sha[:12]}` and what invariant "
                        "must hold under edge-case inputs."
                    ),
                )
            )

    paths_display = ", ".join(changed_paths) if changed_paths else "(no files listed)"
    rubric = {
        "version": f"transfer-{commit_sha[:12]}",
        "commit_sha": commit_sha,
        "snapshot_id": snapshot.snapshot_id,
        "changed_paths": changed_paths,
        "criteria": [
            {
                "id": "invariant_verified",
                "mandatory": True,
                "description": f"Independently tests or modifies invariant across {paths_display}.",
            },
            {
                "id": "no_unverified_reliance",
                "mandatory": True,
                "description": "Demonstrates understanding without copying external agent assertions.",
            },
        ],
    }
    exercise_id = f"ex-transfer-{commit_sha[:10]}"
    transfer_exercise = ExerciseVersion(
        exercise_version_id=f"{exercise_id}@1",
        exercise_id=exercise_id,
        skill_id=primary_skill,
        skill_version=1,
        version=1,
        kind=ExerciseKind.TRANSFER,
        difficulty=3,
        expected_minutes=15,
        runner="manual",
        verification_kind=VerificationKind.RUBRIC_ONLY,
        prompt=(
            f"Post-implementation transfer verification for commit {commit_sha} touching {paths_display}. "
            "Without AI assistance, write a targeted regression test or trace a representative failure path "
            "proving the modified behavior holds for edge cases."
        ),
        hints={
            "H1": f"Focus on the boundary conditions modified in {paths_display}.",
            "H2": "State the invariant before and after the hunk, then isolate the smallest failing input.",
        },
        rubric=rubric,
        fixture_hash=_hash_json({"commit_sha": commit_sha, "changed_paths": changed_paths}),
        test_hash=_hash_json({"commit_sha": commit_sha, "hunks": [h.header for h in hunks]}),
        rubric_hash=_hash_json(rubric),
        is_transfer=True,
    )

    return DiffReviewPackage(
        commit_sha=commit_sha,
        commit_ref=commit_ref,
        snapshot_id=snapshot.snapshot_id,
        changed_paths=changed_paths,
        diff_text=redacted_diff,
        hunks=hunks,
        reported_evidence=reported_evidence,
        verified_status=verified_status,
        guided_review_prompts=prompts,
        transfer_exercise=transfer_exercise,
    )
