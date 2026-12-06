"""Conformance tests for all 8 curriculum packs, fixtures, Section 7.5 ML lab, and A23-A25/A30."""

from __future__ import annotations

import csv
import json
import py_compile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pypdfium2 as pdfium
import pytest
import yaml

from forge_core.config import RunnerConfig, resolve_repo_root
from forge_core.domain import ExerciseKind, RunOutcome, VerificationKind
from forge_core.errors import ValidationError
from forge_core.learning.graph import load_curriculum
from forge_core.learning.ml_lab import run_ml_learning_lab
from forge_core.retrieval.source_index import SourceIndex
from forge_core.runner.controller import TrustedTestController
from forge_core.runner.isolation import check_isolation
from forge_core.runner.quarantine import validate_exercise_quarantine

EXPECTED_PACK_DIRS = (
    "01_fundamentals",
    "02_backend_supabase",
    "03_aws",
    "04_rust",
    "05_pdfium_systems",
    "06_ml_llm",
    "07_frontend_perf",
    "08_interviews_ownership",
)


def _repo_root() -> Path:
    return resolve_repo_root()


def _load_pack_exercise_dirs(packs_root: Path) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    for pack_yaml in sorted(packs_root.glob("*/pack.yaml")):
        raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8"))
        for ex in raw["exercises"]:
            mapping[f"{ex['exercise_id']}@{ex['version']}"] = pack_yaml.parent
    return mapping


def test_all_eight_curriculum_packs_load_and_satisfy_contract() -> None:
    """All 8 packs load cleanly as an acyclic DAG with required exercises, sources, misconceptions, and files."""
    packs_root = _repo_root() / "content" / "packs"
    actual_dirs = sorted(p.name for p in packs_root.iterdir() if p.is_dir())
    assert actual_dirs == sorted(EXPECTED_PACK_DIRS)

    graph = load_curriculum(packs_root)
    assert len(graph.topological_order) == len(graph.skills)
    assert len(graph.skills) >= 48
    assert len(graph.exercises) >= 40

    # Every skill references cached curated sources present in graph.sources and defines misconceptions.
    for skill_id, sv in graph.skill_versions.items():
        assert sv.sources, f"Skill {skill_id} is missing curated sources."
        for origin in sv.sources:
            assert origin in graph.sources, f"Skill {skill_id} references undefined source {origin!r}."
            src = graph.sources[origin]
            assert src.retrieval_status == "cached"
            assert src.content.strip()
        assert sv.misconceptions, f"Skill {skill_id} is missing misconceptions."
        for item in sv.misconceptions:
            assert item.get("id") and item.get("summary") and item.get("remediation")

    # Index all pack sources cleanly into SQLite FTS5 SourceIndex.
    idx = SourceIndex(":memory:")
    try:
        chunks = idx.index_sources(list(graph.sources.values()), scope="pack_doc")
        assert len(chunks) >= len(graph.sources)
        hits = idx.search("Row-Level Security owner_id")
        assert hits
    finally:
        idx.close()

    # Check pack-level requirements per SPEC §5.1 & §5.2.
    ex_dirs = _load_pack_exercise_dirs(packs_root)
    exercises_by_pack: dict[str, list] = {}
    for evid, ex in graph.exercises.items():
        skill = graph.skills[ex.skill_id]
        exercises_by_pack.setdefault(skill.pack_id, []).append(ex)

        pdir = ex_dirs[evid]
        assert ex.prompt.strip()
        assert ex.prompt_vi and ex.prompt_vi.strip(), f"Exercise {evid} missing Vietnamese explanation."
        assert {"H1", "H2", "H3", "H4"}.issubset(ex.hints.keys())
        assert ex.rubric.get("criteria"), f"Exercise {evid} missing rubric criteria."
        assert ex.solution_ref and (pdir / ex.solution_ref).is_file(), f"Missing solution_ref for {evid}"
        assert ex.negative_solution_ref and (pdir / ex.negative_solution_ref).is_file(), (
            f"Missing negative_solution_ref for {evid}"
        )

    assert len(exercises_by_pack) == 8
    for pack_id, pack_exs in exercises_by_pack.items():
        kinds = {ex.kind for ex in pack_exs}
        assert ExerciseKind.DIAGNOSTIC in kinds, f"{pack_id} missing diagnostic"
        assert ExerciseKind.TRANSFER in kinds, f"{pack_id} missing transfer"
        assert ExerciseKind.RECALL in kinds, f"{pack_id} missing recall"
        assert ExerciseKind.DEBUGGING in kinds, f"{pack_id} missing debugging"
        runnable_labs = [
            ex
            for ex in pack_exs
            if ex.kind in (ExerciseKind.IMPLEMENTATION, ExerciseKind.DEBUGGING)
            and ex.runner != "manual"
            and ex.public_tests
            and ex.protected_tests
        ]
        assert runnable_labs, f"{pack_id} missing runnable lab with public/protected tests"


def test_a23_postgres_rls_pack_fixture_and_two_user_contract() -> None:
    """A23: Backend RLS lab defines alice/bob tests, RLS enablement, and owner-only SQL policies."""
    packs_root = _repo_root() / "content" / "packs"
    graph = load_curriculum(packs_root)
    rls_ex = graph.exercises["backend-impl-rls-tasks@1"]

    assert rls_ex.runner == "postgres-rls"
    assert rls_ex.entry_command_template == "postgres_rls"
    assert rls_ex.verification_kind == VerificationKind.VERIFIED_EXECUTION

    all_cases = [*rls_ex.public_tests, *rls_ex.protected_tests]
    actors = {json.loads(c["input_json"])["actor"] for c in all_cases}
    assert {"alice", "bob"}.issubset(actors)
    assert any(json.loads(c["expected_json"]).get("allowed") is False for c in all_cases)

    pack_dir = packs_root / "02_backend_supabase"
    good_sql = (pack_dir / rls_ex.solution_ref).read_text(encoding="utf-8")
    bad_sql = (pack_dir / rls_ex.negative_solution_ref).read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in good_sql.upper()
    for verb in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert f"FOR {verb}" in good_sql.upper()
    assert "USING (true)" in bad_sql


def test_a24_simulated_labels_vs_real_pypdfium2_execution() -> None:
    """A24: AWS & PDFium simulator exercises carry explicit simulation labels; pypdfium2 reads sample.pdf."""
    root = _repo_root()
    graph = load_curriculum(root / "content" / "packs")

    aws_debug = graph.exercises["aws-debug-s3-denied@1"]
    aws_impl = graph.exercises["aws-impl-presigned-url@1"]
    pdf_sim = graph.exercises["pdfium-debug-sim-lifecycle@1"]
    pdf_real = graph.exercises["pdfium-impl-real-pypdfium2@1"]

    for sim_ex in (aws_debug, aws_impl, pdf_sim):
        assert sim_ex.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
        assert sim_ex.simulation_label and "Simulated" in sim_ex.simulation_label

    assert aws_debug.simulation_label == "Simulated AWS IAM & S3 fixture environment (not live AWS)"
    assert pdf_sim.simulation_label == "Simulated PDFium handle-lifecycle sandbox (not native libpdfium)"

    assert pdf_real.runner == "pdfium-real"
    assert pdf_real.verification_kind == VerificationKind.REAL_LIBRARY_EXECUTION
    assert pdf_real.simulation_label is None

    # Verify bundled sample.pdf directly via real pypdfium2 library.
    sample_pdf = root / "content" / "fixtures" / "sample.pdf"
    assert sample_pdf.is_file()
    doc = pdfium.PdfDocument(str(sample_pdf))
    try:
        assert len(doc) == 2
        p0 = doc[0]
        try:
            assert p0.get_size() == (612.0, 792.0)
            tp0 = p0.get_textpage()
            try:
                assert "FORGE PDFium Sample Page 1" in tp0.get_text_bounded()
            finally:
                tp0.close()
        finally:
            p0.close()
    finally:
        doc.close()


def test_all_python_solutions_compile_and_pass_blackbox_cases() -> None:
    """Verify every Python reference solution compiles and passes tests, while negative solutions fail."""
    root = _repo_root()
    packs_root = root / "content" / "packs"
    graph = load_curriculum(packs_root)
    ex_dirs = _load_pack_exercise_dirs(packs_root)
    py_exe = sys.executable

    checked_python = 0
    for evid, ex in sorted(graph.exercises.items()):
        pdir = ex_dirs[evid]
        sol_path = pdir / str(ex.solution_ref)
        neg_path = pdir / str(ex.negative_solution_ref)
        if sol_path.suffix != ".py":
            continue
        checked_python += 1
        py_compile.compile(str(sol_path), doraise=True)
        py_compile.compile(str(neg_path), doraise=True)

        cases = [*ex.public_tests, *ex.protected_tests]
        assert cases, f"Python exercise {evid} must have black-box test cases"
        for case in cases:
            res = subprocess.run(
                [py_exe, str(sol_path)],
                input=case["input_json"],
                text=True,
                capture_output=True,
                cwd=str(root),
                check=True,
            )
            assert json.loads(res.stdout) == json.loads(case["expected_json"]), (evid, case["name"])

        neg_failed = False
        for case in cases:
            res = subprocess.run(
                [py_exe, str(neg_path)],
                input=case["input_json"],
                text=True,
                capture_output=True,
                cwd=str(root),
            )
            if res.returncode != 0 or json.loads(res.stdout) != json.loads(case["expected_json"]):
                neg_failed = True
                break
        assert neg_failed, f"Negative Python solution unexpectedly passed all cases for {evid}"

    assert checked_python >= 10


def test_a25_rust_solutions_compile_and_verify_negative_mutations() -> None:
    """A25: Rust solutions compile cleanly with rustc --edition 2021 and pass blackbox tests; negatives fail."""
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("BLOCKED: rustc compiler is not available in PATH")

    packs_root = _repo_root() / "content" / "packs"
    graph = load_curriculum(packs_root)
    ex_dirs = _load_pack_exercise_dirs(packs_root)

    rust_exs = [ex for ex in graph.exercises.values() if ex.runner == "rust"]
    assert len(rust_exs) == 3

    compiled_bad = 0
    compile_failed_bad = 0
    for ex in rust_exs:
        assert ex.entry_command_template == "rust_blackbox"
        assert ex.verification_kind == VerificationKind.VERIFIED_EXECUTION
        pdir = ex_dirs[ex.exercise_version_id]
        sol_path = pdir / str(ex.solution_ref)
        neg_path = pdir / str(ex.negative_solution_ref)

        with tempfile.TemporaryDirectory() as tmp:
            sol_bin = Path(tmp) / "sol_bin"
            subprocess.run(
                [rustc, "--edition", "2021", "-O", str(sol_path), "-o", str(sol_bin)],
                check=True,
                capture_output=True,
                text=True,
            )
            cases = [*ex.public_tests, *ex.protected_tests]
            assert cases
            for case in cases:
                proc = subprocess.run(
                    [str(sol_bin)],
                    input=case["input_json"],
                    text=True,
                    capture_output=True,
                    check=True,
                )
                assert json.loads(proc.stdout) == json.loads(case["expected_json"]), (
                    ex.exercise_id,
                    case["name"],
                )

            neg_bin = Path(tmp) / "neg_bin"
            comp = subprocess.run(
                [rustc, "--edition", "2021", str(neg_path), "-o", str(neg_bin)],
                capture_output=True,
                text=True,
            )
            if comp.returncode != 0:
                compile_failed_bad += 1
            else:
                compiled_bad += 1
                neg_failed = False
                for case in cases:
                    proc = subprocess.run(
                        [str(neg_bin)],
                        input=case["input_json"],
                        text=True,
                        capture_output=True,
                    )
                    if proc.returncode != 0:
                        neg_failed = True
                        break
                    if json.loads(proc.stdout) != json.loads(case["expected_json"]):
                        neg_failed = True
                        break
                assert neg_failed, f"Negative Rust solution unexpectedly passed all cases for {ex.exercise_id}"

    assert compile_failed_bad >= 1
    assert compiled_bad >= 1


def test_a30_ml_learning_lab_reproducibility_and_leak_free_metrics(tmp_path: Path) -> None:
    """A30: ML Learning Lab runs deterministically on synthetic CSV with manual/code BKT trace and 3 models."""
    csv_path = _repo_root() / "content" / "fixtures" / "ml_synthetic_events.csv"
    assert csv_path.is_file()

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 120
    assert all(r["synthetic"] == "true" for r in rows)
    assert len({r["skill_id"] for r in rows}) == 4

    res1 = run_ml_learning_lab(seed=42)
    res2 = run_ml_learning_lab(seed=42)
    assert res1 == res2

    assert res1.synthetic is True
    assert "synthetic" in res1.disclaimer.lower()
    assert res1.split_strategy == "chronological"
    assert res1.total_rows == 120
    assert res1.train_count == 84
    assert res1.test_count == 36
    assert res1.train_count + res1.test_count == res1.total_rows

    # Verify chronological order: max train timestamp <= min test timestamp.
    train_ts = [r["timestamp"] for r in rows[: res1.train_count]]
    test_ts = [r["timestamp"] for r in rows[res1.train_count :]]
    assert max(train_ts) <= min(test_ts)

    # Verify manual vs LearnerModel.update BKT trace matches A09/A10/A11.
    assert len(res1.bkt_trace) == 5
    assert all(step.matches_code for step in res1.bkt_trace)
    step1 = res1.bkt_trace[0]
    assert step1.p_before == pytest.approx(0.25)
    assert step1.manual_posterior == pytest.approx(0.60, abs=1e-6)
    assert step1.manual_updated_p == pytest.approx(0.648, abs=1e-6)

    assert set(res1.models.keys()) == {"constant_rate", "bkt_baseline", "logistic_regression"}
    for name, metrics in res1.models.items():
        assert 0.0 <= metrics.accuracy <= 1.0, name
        assert metrics.log_loss >= 0.0, name
        assert 0.0 <= metrics.brier_score <= 1.0, name
        cm = metrics.confusion_matrix
        assert len(cm) == 2 and len(cm[0]) == 2 and len(cm[1]) == 2
        assert sum(sum(row) for row in cm) == res1.test_count

    # LogisticRegression and BKT baseline outperform constant training-rate baseline under chronological progression.
    assert res1.models["logistic_regression"].accuracy > res1.models["constant_rate"].accuracy
    assert res1.models["bkt_baseline"].brier_score < res1.models["constant_rate"].brier_score

    # Reject datasets missing explicit synthetic=true labeling.
    unlabeled_csv = tmp_path / "unlabeled.csv"
    with unlabeled_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        for row in rows[:30]:
            bad_row = dict(row)
            bad_row["synthetic"] = "false"
            writer.writerow(bad_row)
    with pytest.raises(ValidationError, match="synthetic=true"):
        run_ml_learning_lab(csv_path=unlabeled_csv, seed=42)


@pytest.mark.docker
@pytest.mark.postgres
def test_docker_quarantine_all_executable_pack_exercises() -> None:
    """Validate all 18 executable/simulated/Postgres/Rust/PDFium pack labs via real Docker quarantine."""
    cfg = RunnerConfig()
    status = check_isolation(cfg)
    if not status.available:
        pytest.skip(f"BLOCKED: {status.reason}")

    root = _repo_root()
    packs_root = root / "content" / "packs"
    graph = load_curriculum(packs_root)
    ex_dirs = _load_pack_exercise_dirs(packs_root)
    controller = TrustedTestController(fixtures_dir=root / "content" / "fixtures")

    quarantined = 0
    for evid, ex in sorted(graph.exercises.items()):
        report = validate_exercise_quarantine(ex, ex_dirs[evid], controller, config=cfg)
        assert report.passed is True
        if ex.runner != "manual":
            quarantined += 1
            assert report.solution_run_outcome == RunOutcome.PASSED
            assert report.negative_run_outcome in (
                RunOutcome.FAILED_ASSERTIONS,
                RunOutcome.COMPILE_ERROR,
                RunOutcome.RUNTIME_ERROR,
            )

    assert quarantined == 18
