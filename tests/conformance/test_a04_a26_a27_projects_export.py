"""Conformance tests for SPEC Section 12 gates A04, A26, and A27 (Projects & Portfolio Export)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from forge_core.config import ForgeConfig, ProviderEndpointConfig, ProvidersConfig
from forge_core.domain.models import (
    AssistanceMode,
    Attempt,
    AttemptState,
    Decision,
    ExerciseKind,
    Grade,
    HintLevel,
    Learner,
    LearningEvent,
    MasteryLabel,
    MasteryView,
    Project,
    Review,
    ReviewState,
    Run,
    RunOutcome,
    SelfAttestation,
    VerificationKind,
)
from forge_core.errors import ValidationError
from forge_core.export import export_portfolio_evidence
from forge_core.learning.graph import load_curriculum
from forge_core.projects import (
    approve_project_skill,
    detect_stale_snapshot,
    generate_handoff_markdown,
    import_commit_diff,
    import_project_snapshot,
    propose_project_skills,
)
from forge_core.retrieval.source_index import SourceIndex
from forge_core.storage.db import Database
from forge_core.storage.repositories import ForgeRepository
from forge_core.tutoring.provider import FakeModelProvider, ProviderGateway
from forge_core.tutoring.roles import CurriculumPlanner


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "FORGE Tester")
    _git(repo, "config", "user.email", "tester@forge.local")


def _snapshot_mtimes(root: Path) -> dict[str, int]:
    mtimes: dict[str, int] = {}
    for current_dir, dirnames, filenames in os.walk(root, followlinks=False):
        if ".git" in dirnames:
            dirnames.remove(".git")
        cur = Path(current_dir)
        for name in filenames:
            p = cur / name
            if not p.is_symlink():
                mtimes[str(p.relative_to(root))] = p.stat().st_mtime_ns
    return mtimes


def test_a04_readonly_repo_import_excludes_symlinks_and_secrets(tmp_path: Path) -> None:
    """A04: External symlinks, .env, private keys, and binary files are excluded; tokens redacted; repo untouched."""
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_secret = outside / "host_secret.txt"
    outside_secret.write_text("OUTSIDE_HOST_SECRET_DO_NOT_READ", encoding="utf-8")

    outside_dir = outside / "ext_dir"
    outside_dir.mkdir()
    (outside_dir / "escape.py").write_text("SECRET_FROM_EXTERNAL_DIR = 'leak'", encoding="utf-8")

    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "src").mkdir()
    py_file = repo / "src" / "cache.py"
    py_file.write_text(
        "class DocumentCache:\n"
        "    def invalidate(self, doc_id: str) -> None:\n"
        "        pass\n"
        "\n"
        "def clear_all() -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    ts_file = repo / "src" / "editor.ts"
    ts_file.write_text(
        "export class EditorView {\n"
        "  unmount() {\n"
        "    return true;\n"
        "  }\n"
        "}\n"
        "export const renderPage = () => 1;\n",
        encoding="utf-8",
    )
    rs_file = repo / "src" / "engine.rs"
    rs_file.write_text(
        "pub struct PdfHandle { id: u64 }\n"
        "pub fn release_handle(h: PdfHandle) {}\n",
        encoding="utf-8",
    )

    fake_openai = "sk-test1234567890abcdefghijklmnop"
    fake_aws = "AKIAIOSFODNN7EXAMPLE"
    fake_ghp = "ghp_1234567890abcdefghijklmnop"
    config_src = repo / "src" / "tokens_fixture.py"
    config_src.write_text(
        f'OPENAI_KEY = "{fake_openai}"\n'
        f'AWS_KEY = "{fake_aws}"\n'
        f'GITHUB_TOKEN = "{fake_ghp}"\n'
        "PEM = '''-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA12345\n"
        "-----END RSA PRIVATE KEY-----'''\n",
        encoding="utf-8",
    )

    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "initial commit")

    # Add untracked secret fixtures, exclusions, binary asset, and external symlinks.
    (repo / ".env").write_text("DATABASE_URL=postgres://secret:pass@localhost/db\n", encoding="utf-8")
    (repo / ".env.local").write_text("API_SECRET=supersecret\n", encoding="utf-8")
    (repo / "private.key").write_text("-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    (repo / "cert.pem").write_text("-----BEGIN CERTIFICATE-----\nCERT\n-----END CERTIFICATE-----\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "dep.js").write_text("console.log('ignored');\n", encoding="utf-8")
    (repo / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (repo / "src" / "notes.tmp").write_text("temp notes excluded via extra_exclusions", encoding="utf-8")

    try:
        (repo / "external_secret.txt").symlink_to(outside_secret)
        (repo / "external_dir_link").symlink_to(outside_dir, target_is_directory=True)
        (repo / "alias_to_env.txt").symlink_to(repo / ".env")
    except OSError as exc:
        pytest.skip(f"Symlink creation unsupported in current environment: {exc}")

    status_before = _git(repo, "status", "--porcelain")
    mtimes_before = _snapshot_mtimes(repo)

    bundle = import_project_snapshot(repo, config=ForgeConfig(), extra_exclusions=["*.tmp"])

    status_after = _git(repo, "status", "--porcelain")
    mtimes_after = _snapshot_mtimes(repo)
    assert status_after == status_before
    assert mtimes_after == mtimes_before

    assert bundle.snapshot.commit_sha is not None
    assert len(bundle.snapshot.commit_sha) == 40
    assert all("\\" not in f for f in bundle.files)
    assert set(bundle.files) == {"src/cache.py", "src/editor.ts", "src/engine.rs", "src/tokens_fixture.py"}

    assert bundle.excluded_reasons.get("external_secret.txt") == "symlink_outside_root"
    assert bundle.excluded_reasons.get("external_dir_link") == "symlink_outside_root"
    assert bundle.excluded_reasons.get("alias_to_env.txt") == "excluded_pattern"
    assert bundle.excluded_reasons.get("src/notes.tmp") == "excluded_pattern"
    assert bundle.excluded_reasons.get(".env") == "excluded_pattern"
    assert bundle.excluded_reasons.get(".env.local") == "excluded_pattern"
    assert bundle.excluded_reasons.get("private.key") == "excluded_pattern"
    assert bundle.excluded_reasons.get("cert.pem") == "excluded_pattern"
    assert bundle.excluded_reasons.get("node_modules") == "excluded_pattern"
    assert bundle.excluded_reasons.get("logo.png") == "binary_file"
    assert bundle.excluded_count == len(bundle.excluded_reasons)

    all_content = "\n".join(src.content for src in bundle.sources)
    for forbidden in (
        "OUTSIDE_HOST_SECRET_DO_NOT_READ",
        "SECRET_FROM_EXTERNAL_DIR",
        "DATABASE_URL=postgres://secret:pass@localhost/db",
        "API_SECRET=supersecret",
        fake_openai,
        fake_aws,
        fake_ghp,
        "MIIEowIBAAKCAQEA12345",
    ):
        assert forbidden not in all_content
    assert "[REDACTED_SECRET]" in all_content
    assert bundle.redacted_count >= 4

    # Verify symbol inventory extracted Python AST, TS, and Rust symbols.
    sym_names = {(s.path, s.name, s.kind, s.language) for s in bundle.symbols}
    assert ("src/cache.py", "DocumentCache", "class", "python") in sym_names
    assert ("src/cache.py", "DocumentCache.invalidate", "method", "python") in sym_names
    assert ("src/cache.py", "clear_all", "function", "python") in sym_names
    assert ("src/editor.ts", "EditorView", "class", "typescript") in sym_names
    assert ("src/editor.ts", "renderPage", "function", "typescript") in sym_names
    assert ("src/engine.rs", "PdfHandle", "struct", "rust") in sym_names
    assert ("src/engine.rs", "release_handle", "function", "rust") in sym_names

    # Verify SourceIndex integration keeps excluded files & raw tokens out of retrieval.
    index = SourceIndex(":memory:")
    chunks = index.index_sources(bundle.sources, project_id=bundle.project.project_id, scope="repo_snapshot")
    assert chunks
    assert index.search("DocumentCache", project_id=bundle.project.project_id)
    assert not index.search("OUTSIDE_HOST_SECRET_DO_NOT_READ", project_id=bundle.project.project_id)
    assert not index.search(fake_openai, project_id=bundle.project.project_id)
    index.close()

    # Verify unchanged repo is not stale, and editing an included file makes snapshot stale.
    assert detect_stale_snapshot(repo, bundle.snapshot, config=ForgeConfig()) is False
    py_file.write_text(py_file.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    assert detect_stale_snapshot(repo, bundle.snapshot, config=ForgeConfig()) is True
    refreshed = import_project_snapshot(repo, project_id=bundle.project.project_id, config=ForgeConfig())
    assert refreshed.snapshot.dirty_hash != bundle.snapshot.dirty_hash

    # Verify file count budget enforcement skips excess files deterministically.
    budgeted = import_project_snapshot(repo, config=ForgeConfig(), max_files=1)
    assert budgeted.snapshot.file_count == 1
    assert "file_count_budget_exceeded" in budgeted.excluded_reasons.values()

    # Verify DB persistence roundtrip for Project, Snapshot, and Source.
    db = Database(tmp_path / "forge.db")
    db.migrate()
    db_repo = ForgeRepository(db)
    db_repo.upsert(bundle.project.model_copy(update={"latest_snapshot_id": None}))
    db_repo.upsert(bundle.snapshot)
    db_repo.upsert(bundle.project)
    for src in bundle.sources:
        db_repo.upsert(src, project_id=bundle.project.project_id)
    assert db_repo.get(type(bundle.snapshot), bundle.snapshot.snapshot_id) == bundle.snapshot


def test_a26_handoff_and_diff_import_workflow(tmp_path: Path) -> None:
    """A26: Ticket mapping, decision capture, Markdown handoff, read-only diff import, and transfer task."""
    repo = tmp_path / "pdf_app"
    _init_git_repo(repo)
    (repo / "src").mkdir()
    editor_path = repo / "src" / "editor.ts"
    cache_path = repo / "src" / "cache.py"
    editor_path.write_text(
        "export class EditorView {\n"
        "  unmount() {\n"
        "    return clearPageCache();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    cache_path.write_text(
        "class PageCache:\n"
        "    def evict_page(self, page_id: str) -> None:\n"
        "        pass\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "baseline pdf editor")

    bundle = import_project_snapshot(repo, project_id="proj-pdf", root_alias="pdf-editor", config=ForgeConfig())

    curriculum = load_curriculum(
        [
            {
                "pack_id": "pack.frontend",
                "version": 1,
                "title": "Frontend & Caching",
                "track": "frontend",
                "skills": [
                    {
                        "skill_id": "ui.lifecycle",
                        "version": 1,
                        "title": "Component Lifecycle and Unmount Cleanup",
                        "description": "Manage view unmount cleanup and rerender boundaries.",
                        "objectives": ["implementation"],
                    },
                    {
                        "skill_id": "cache.invalidation",
                        "version": 1,
                        "title": "Cache Key Design and Eviction",
                        "description": "Design cache keys and evict stale page entries.",
                        "objectives": ["debugging"],
                    },
                    {
                        "skill_id": "sql.rls",
                        "version": 1,
                        "title": "Postgres Row-Level Security",
                        "description": "Isolate multi-tenant database rows.",
                        "objectives": ["implementation"],
                    },
                ],
                "exercises": [],
            }
        ]
    )

    ticket = "Switching between Editor and Organizer rerenders too many pages"
    proposed = propose_project_skills(bundle, curriculum, ticket, session_id="tkt1")
    proposed_ids = {ps.skill_id for ps in proposed}
    assert "ui.lifecycle" in proposed_ids
    assert "cache.invalidation" in proposed_ids
    assert "sql.rls" not in proposed_ids
    for ps in proposed:
        assert ps.approval_status == "proposed"
        assert ps.hypothesis.startswith("Hypothesis (unconfirmed):")
        assert ps.source_spans
        for span in ps.source_spans:
            assert "path" in span and span["line_start"] >= 1 and span["line_end"] >= span["line_start"]

    # Also verify CurriculumPlanner integration path when active provider is configured.
    fake_planner_provider = FakeModelProvider(
        responses=[
            {
                "items": [
                    {
                        "skill_id": "cache.invalidation",
                        "relevance": 0.92,
                        "hypothesis": "Eviction key may omit view mode.",
                        "source_spans": [{"ref": "src/cache.py", "line_start": 1, "line_end": 3}],
                    }
                ]
            }
        ]
    )
    gw = ProviderGateway(
        ForgeConfig(
            providers=ProvidersConfig(
                active="fake",
                configs={"fake": ProviderEndpointConfig(kind="fake", model="fake-v1")},
            )
        ),
        {"fake": fake_planner_provider},
    )
    planned = propose_project_skills(bundle, curriculum, ticket, planner=CurriculumPlanner(gw))
    assert len(planned) == 1
    assert planned[0].approval_status == "proposed"
    assert planned[0].hypothesis.startswith("Hypothesis (unconfirmed):")
    assert planned[0].source_spans[0]["path"] == "src/cache.py"

    # Learner approves relevant skills and rejects others.
    approved = [
        approve_project_skill(ps, ps.skill_id == "cache.invalidation")
        for ps in proposed
    ]
    assert any(ps.approval_status == "approved" for ps in approved)
    assert any(ps.approval_status == "rejected" for ps in approved)

    decision = Decision(
        decision_id="dec-pdf-1",
        learner_id="learner-1",
        project_id=bundle.project.project_id,
        snapshot_id=bundle.snapshot.snapshot_id,
        ticket_id="ticket-rerender",
        question="What should own document cache invalidation across Editor and Organizer?",
        chosen_option="Shared DocumentStore keyed by (doc_id, zoom, page_num)",
        alternatives=["Per-component local state"],
        learner_rationale="Prevents redundant PDFium renders when toggling views while freeing handles on close.",
        verification_links=[],
        created_at="2026-02-01T10:00:00+00:00",
    )

    handoff_md = generate_handoff_markdown(
        bundle.project,
        bundle.snapshot,
        "Fix excessive page rerenders on Editor/Organizer switch",
        ticket,
        approved,
        [decision],
        predictions=["Unmounting EditorView without shared cache triggers full page decode on return."],
        permitted_paths=["src/editor.ts", "src\\cache.py"],
        acceptance_criteria=["Switching views reuses cached bitmaps for unchanged zoom/page."],
        risks=["Do not leak native PDF handles when document closes."],
    )
    assert "cache.invalidation" in handoff_md
    assert "ui.lifecycle" not in handoff_md  # Rejected skill must not appear as approved.
    assert "Shared DocumentStore keyed by (doc_id, zoom, page_num)" in handoff_md
    assert "Unmounting EditorView without shared cache triggers full page decode on return." in handoff_md
    assert "`src/cache.py`" in handoff_md
    assert "not independently verified" in handoff_md

    with pytest.raises(ValidationError):
        generate_handoff_markdown(
            bundle.project,
            bundle.snapshot,
            "Bad path test",
            ticket,
            approved,
            [decision],
            [],
            ["../outside.py"],
            [],
            [],
        )

    # Simulate external agent committing an implementation change.
    cache_path.write_text(
        "class PageCache:\n"
        "    def __init__(self) -> None:\n"
        "        self._entries: dict[tuple[str, int], bytes] = {}\n"
        "\n"
        "    def evict_page(self, page_id: str) -> None:\n"
        "        for key in [k for k in self._entries if k[0] == page_id]:\n"
        "            self._entries.pop(key, None)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "src/cache.py")
    _git(repo, "commit", "-m", "key page cache by doc and zoom")
    new_sha = _git(repo, "rev-parse", "HEAD").strip()

    status_before = _git(repo, "status", "--porcelain")
    mtimes_before = _snapshot_mtimes(repo)

    diff_pkg = import_commit_diff(
        repo,
        "HEAD",
        snapshot=bundle.snapshot,
        approved_skills=approved,
        reported_test_output="pytest tests/test_cache.py: 3 passed in 0.12s",
    )

    assert _git(repo, "status", "--porcelain") == status_before
    assert _snapshot_mtimes(repo) == mtimes_before

    assert diff_pkg.commit_sha == new_sha
    assert diff_pkg.changed_paths == ["src/cache.py"]
    assert diff_pkg.hunks
    assert diff_pkg.reported_evidence.label == "Reported by external agent — not independently verified"
    assert diff_pkg.reported_evidence.independently_verified is False
    assert "3 passed" in (diff_pkg.reported_evidence.raw_output or "")
    assert diff_pkg.verified_status == "pending_independent_rerun"
    assert diff_pkg.guided_review_prompts
    assert any(p.path == "src/cache.py" for p in diff_pkg.guided_review_prompts)

    transfer = diff_pkg.transfer_exercise
    assert transfer.is_transfer is True
    assert transfer.kind == ExerciseKind.TRANSFER
    assert transfer.skill_id == "cache.invalidation"
    assert transfer.verification_kind != VerificationKind.VERIFIED_EXECUTION
    assert new_sha in transfer.prompt
    assert "src/cache.py" in transfer.prompt
    assert transfer.rubric["commit_sha"] == new_sha
    assert transfer.rubric["changed_paths"] == ["src/cache.py"]

    with pytest.raises(ValidationError):
        import_commit_diff(repo, "--flag-injection", snapshot=bundle.snapshot, approved_skills=approved)
    with pytest.raises(ValidationError):
        import_commit_diff(repo, "deadbeefdeadbeef", snapshot=bundle.snapshot, approved_skills=approved)


def test_a27_portfolio_export_citations_and_redaction() -> None:
    """A27: Portfolio cites real evidence IDs, separates simulated/assisted/verified, forbids invented claims, and redacts secrets."""
    now = "2026-02-10T12:00:00+00:00"
    learner = Learner(learner_id="learner-1", created_at=now)
    project = Project(
        project_id="proj-1",
        root_alias="pdf-app",
        root_path="/tmp/pdf-app",
        latest_snapshot_id="snap-1",
        created_at=now,
    )

    secret_sk = "sk-proj-1234567890abcdefghij"
    secret_aws = "AKIAIOSFODNN7EXAMPLE"
    secret_ghp = "ghp_1234567890abcdefghij"

    attempts = [
        Attempt(
            attempt_id="att-verified",
            learner_id="learner-1",
            exercise_version_id="ex-rls@1",
            skill_id="sql.rls",
            mode=AssistanceMode.INDEPENDENT,
            is_assisted=False,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.INDEPENDENT,
            created_at="2026-02-10T10:00:00+00:00",
            submitted_at="2026-02-10T10:05:00+00:00",
            updated_at="2026-02-10T10:05:00+00:00",
        ),
        Attempt(
            attempt_id="att-sim",
            learner_id="learner-1",
            exercise_version_id="ex-pdfium@1",
            skill_id="wasm.handles",
            mode=AssistanceMode.INDEPENDENT,
            is_assisted=False,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.DOCS_ONLY,
            created_at="2026-02-10T11:00:00+00:00",
            submitted_at="2026-02-10T11:05:00+00:00",
            updated_at="2026-02-10T11:05:00+00:00",
        ),
        Attempt(
            attempt_id="att-assisted",
            learner_id="learner-1",
            exercise_version_id="ex-cache@1",
            skill_id="cache.invalidation",
            mode=AssistanceMode.TUTOR,
            is_assisted=True,
            highest_hint_level=HintLevel.H2,
            state=AttemptState.GRADED,
            self_attestation=SelfAttestation.AI_ASSISTED,
            created_at="2026-02-10T11:30:00+00:00",
            submitted_at="2026-02-10T11:35:00+00:00",
            updated_at="2026-02-10T11:35:00+00:00",
        ),
    ]

    runs = [
        Run(
            run_id="run-verified",
            attempt_id="att-verified",
            runner_identity="postgres:16",
            fixture_version="1",
            suite_version="1",
            verification_kind=VerificationKind.VERIFIED_EXECUTION,
            outcome=RunOutcome.PASSED,
            exit_reason="ok",
            passed_tests=4,
            total_tests=4,
            created_at="2026-02-10T10:05:00+00:00",
        ),
        Run(
            run_id="run-sim",
            attempt_id="att-sim",
            runner_identity="forge-sim-pdfium:v1",
            fixture_version="1",
            suite_version="1",
            verification_kind=VerificationKind.SIMULATED_ENVIRONMENT,
            simulation_label="PDFium Handle Ownership Simulator (simulated)",
            outcome=RunOutcome.PASSED,
            exit_reason="ok",
            passed_tests=2,
            total_tests=2,
            created_at="2026-02-10T11:05:00+00:00",
        ),
        Run(
            run_id="run-assisted",
            attempt_id="att-assisted",
            runner_identity="forge-runner-polyglot:v1",
            fixture_version="1",
            suite_version="1",
            verification_kind=VerificationKind.VERIFIED_EXECUTION,
            outcome=RunOutcome.PASSED,
            exit_reason="ok",
            passed_tests=2,
            total_tests=2,
            stdout_excerpt=f"debug key={secret_sk}",
            created_at="2026-02-10T11:35:00+00:00",
        ),
    ]

    grades = [
        Grade(
            grade_id="grade-superseded",
            attempt_id="att-verified",
            rubric_version="1",
            result="fail",
            correct=False,
            created_at="2026-02-10T10:04:00+00:00",
        ),
        Grade(
            grade_id="grade-verified",
            attempt_id="att-verified",
            rubric_version="1",
            result="pass",
            correct=True,
            supersedes_grade_id="grade-superseded",
            created_at="2026-02-10T10:05:30+00:00",
        ),
        Grade(
            grade_id="grade-sim",
            attempt_id="att-sim",
            rubric_version="1",
            result="pass",
            correct=True,
            created_at="2026-02-10T11:05:30+00:00",
        ),
        Grade(
            grade_id="grade-assisted",
            attempt_id="att-assisted",
            rubric_version="1",
            result="pass",
            correct=True,
            created_at="2026-02-10T11:35:30+00:00",
        ),
    ]

    decisions = [
        Decision(
            decision_id="dec-1",
            learner_id="learner-1",
            project_id="proj-1",
            snapshot_id="snap-1",
            question="Where should tenant isolation be enforced?",
            chosen_option="PostgreSQL RLS policies",
            alternatives=["App-layer filter only"],
            learner_rationale=f"Enforced in DB even if key {secret_aws} or {secret_ghp} leaks.",
            verification_links=["run-verified", "nonexistent-run-999"],
            created_at="2026-02-10T10:10:00+00:00",
        )
    ]

    masteries = [
        MasteryView(
            learner_id="learner-1",
            skill_id="sql.rls",
            p=0.90,
            model_version="bkt-v1",
            policy_version="policy-v1",
            policy_state=MasteryLabel.INDEPENDENTLY_DEMONSTRATED,
            evidence_ids=["grade-verified"],
            independent_pass_count=2,
            distinct_passed_exercises=["ex-rls@1", "ex-rls-2@1"],
            practical_verified=True,
            updated_at=now,
        ),
        # Unbacked / fabricated mastery views MUST be ignored (no invented claims).
        MasteryView(
            learner_id="learner-1",
            skill_id="invented.no_evidence",
            p=0.95,
            model_version="bkt-v1",
            policy_version="policy-v1",
            policy_state=MasteryLabel.INDEPENDENTLY_DEMONSTRATED,
            evidence_ids=[],
            updated_at=now,
        ),
        MasteryView(
            learner_id="learner-1",
            skill_id="invented.fake_id",
            p=0.95,
            model_version="bkt-v1",
            policy_version="policy-v1",
            policy_state=MasteryLabel.INDEPENDENTLY_DEMONSTRATED,
            evidence_ids=["grade-does-not-exist"],
            updated_at=now,
        ),
    ]

    reviews = [
        Review(
            review_id="rev-1",
            learner_id="learner-1",
            skill_id="sql.rls",
            due_local_date="2026-02-13",
            due_utc="2026-02-13T06:00:00+00:00",
            timezone="America/Chicago",
            interval_index=1,
            state=ReviewState.SCHEDULED,
            updated_at=now,
        )
    ]

    events = [
        LearningEvent(
            event_id="evt-1",
            learner_id="learner-1",
            event_type="GradeAccepted",
            payload={"grade_id": "grade-verified", "note": f"token={secret_sk}"},
            occurred_at=now,
            sequence=1,
            idempotency_key="grade:verified",
        )
    ]

    valid_ids = {
        "att-verified",
        "att-sim",
        "att-assisted",
        "run-verified",
        "run-sim",
        "run-assisted",
        "grade-verified",
        "grade-sim",
        "grade-assisted",
        "dec-1",
        "evt-1",
    }

    export_strict = export_portfolio_evidence(
        learner,
        project=project,
        masteries=masteries,
        attempts=attempts,
        runs=runs,
        grades=grades,
        decisions=decisions,
        reviews=reviews,
        events=events,
        redact_secrets=True,
        include_unverified=False,
    )

    # Every factual claim must cite concrete existing evidence IDs.
    assert export_strict.claims
    for claim in export_strict.claims:
        assert claim.evidence_ids
        assert set(claim.evidence_ids) <= valid_ids

    assert len(export_strict.verified_execution) == 1
    assert export_strict.verified_execution[0].skill_id == "sql.rls"
    assert set(export_strict.verified_execution[0].evidence_ids) == {
        "att-verified",
        "run-verified",
        "grade-verified",
    }

    assert len(export_strict.simulated_environment) == 1
    assert export_strict.simulated_environment[0].skill_id == "wasm.handles"
    assert export_strict.simulated_environment[0].simulation_label == "PDFium Handle Ownership Simulator (simulated)"
    assert "PDFium Handle Ownership Simulator (simulated)" in export_strict.markdown

    # Assisted attempt is excluded when include_unverified=False.
    assert export_strict.assisted_unverified == []
    assert export_strict.json_data["excluded_unverified_count"] == 1

    # Unbacked / fake mastery claims must NEVER appear.
    exported_skills = {s["skill_id"] for s in export_strict.json_data["skills"]}
    assert exported_skills == {"sql.rls"}
    assert "invented.no_evidence" not in export_strict.markdown
    assert "invented.fake_id" not in export_strict.markdown
    assert export_strict.json_data["skipped_unbacked_masteries"] == 2

    # Secrets must be redacted across both Markdown and JSON.
    serialized_json = json.dumps(export_strict.json_data)
    for secret in (secret_sk, secret_aws, secret_ghp):
        assert secret not in export_strict.markdown
        assert secret not in serialized_json
    assert "[REDACTED_SECRET]" in export_strict.markdown
    assert "[REDACTED_SECRET]" in serialized_json

    # With include_unverified=True, assisted work is separated and never promoted to verified_execution.
    export_with_unv = export_portfolio_evidence(
        learner,
        project=project,
        masteries=masteries,
        attempts=attempts,
        runs=runs,
        grades=grades,
        decisions=decisions,
        reviews=reviews,
        events=events,
        redact_secrets=True,
        include_unverified=True,
    )
    assert len(export_with_unv.assisted_unverified) == 1
    assert export_with_unv.assisted_unverified[0].skill_id == "cache.invalidation"
    assert export_with_unv.assisted_unverified[0].verified is False
    assert len(export_with_unv.verified_execution) == 1
    assert "ASSISTED/UNVERIFIED" in export_with_unv.markdown

    # Editable preview before sharing keeps redaction enforced when secrets are pasted.
    edited = export_strict.with_edits(markdown=export_strict.markdown + f"\nNote: {secret_sk}\n")
    assert secret_sk not in edited.markdown
    assert "[REDACTED_SECRET]" in edited.markdown
