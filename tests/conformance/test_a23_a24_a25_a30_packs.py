"""Conformance tests for A23 (Postgres RLS), A24 (Simulated vs real PDFium), A25 (Rust), A30 (ML lab), and Docker quarantine."""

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

from forge_core.config import RunnerConfig, resolve_repo_root
from forge_core.domain import ExerciseKind, ExerciseVersion, RunOutcome, VerificationKind
from forge_core.errors import ValidationError
from forge_core.learning.ml_lab import run_ml_learning_lab
from forge_core.runner.controller import TrustedTestController
from forge_core.runner.isolation import check_isolation
from forge_core.runner.quarantine import validate_exercise_quarantine


def _repo_root() -> Path:
    return resolve_repo_root()


def _rls_exercise() -> tuple[ExerciseVersion, dict[str, str], dict[str, str]]:
    ex = ExerciseVersion(
        exercise_version_id="backend-impl-rls-tasks@1",
        exercise_id="backend-impl-rls-tasks",
        skill_id="backend.rls.owner_policy",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=3,
        expected_minutes=20,
        runner="postgres-rls",
        entry_command_template="postgres_rls",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Enable RLS on tasks and allow each user to read/write only their own rows.",
        file_allowlist=["policy.sql"],
        public_tests=[
            {
                "name": "alice-select-own",
                "input_json": json.dumps({"actor": "alice", "operation": "select", "target_owner": "alice"}),
                "expected_json": json.dumps({"allowed": True, "row_count": 1}),
            },
            {
                "name": "alice-select-bob-denied",
                "input_json": json.dumps({"actor": "alice", "operation": "select", "target_owner": "bob"}),
                "expected_json": json.dumps({"allowed": False, "row_count": 0}),
            },
        ],
        protected_tests=[
            {
                "name": "bob-select-own",
                "input_json": json.dumps({"actor": "bob", "operation": "select", "target_owner": "bob"}),
                "expected_json": json.dumps({"allowed": True, "row_count": 1}),
            },
            {
                "name": "bob-insert-alice-denied",
                "input_json": json.dumps({"actor": "bob", "operation": "insert", "target_owner": "alice"}),
                "expected_json": json.dumps({"allowed": False}),
            },
        ],
        fixture_hash="f-rls",
        test_hash="t-rls",
        rubric_hash="r-rls",
    )
    good_sql = {
        "policy.sql": (
            "ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;\n"
            "CREATE POLICY tasks_select ON tasks FOR SELECT USING (owner_id = current_user);\n"
            "CREATE POLICY tasks_insert ON tasks FOR INSERT WITH CHECK (owner_id = current_user);\n"
            "CREATE POLICY tasks_update ON tasks FOR UPDATE USING (owner_id = current_user) WITH CHECK (owner_id = current_user);\n"
            "CREATE POLICY tasks_delete ON tasks FOR DELETE USING (owner_id = current_user);\n"
        )
    }
    bad_sql = {
        "policy.sql": (
            "ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;\n"
            "CREATE POLICY open_all ON tasks FOR ALL USING (true) WITH CHECK (true);\n"
        )
    }
    return ex, good_sql, bad_sql


def _rust_exercises() -> list[tuple[ExerciseVersion, dict[str, str], dict[str, str]]]:
    ex_borrow = ExerciseVersion(
        exercise_version_id="rust-impl-borrow-len@1",
        exercise_id="rust-impl-borrow-len",
        skill_id="rust.ownership.borrowing",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner="rust",
        entry_command_template="rust_blackbox",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Read a line from stdin and print its trimmed character count.",
        file_allowlist=["main.rs"],
        public_tests=[{"name": "basic", "input_json": "hello\n", "expected_json": 5}],
        protected_tests=[{"name": "spaced", "input_json": "  rust  \n", "expected_json": 4}],
        fixture_hash="f-rs-1",
        test_hash="t-rs-1",
        rubric_hash="r-rs-1",
    )
    good_borrow = {
        "main.rs": (
            "use std::io::{self, Read};\n"
            "fn measure(s: &str) -> usize { s.trim().chars().count() }\n"
            "fn main() {\n"
            "    let mut buf = String::new();\n"
            "    io::stdin().read_to_string(&mut buf).unwrap();\n"
            "    println!(\"{}\", measure(&buf));\n"
            "}\n"
        )
    }
    bad_compile_borrow = {
        "main.rs": (
            "fn consume(s: String) -> usize { s.len() }\n"
            "fn main() {\n"
            "    let s = String::from(\"hi\");\n"
            "    let _a = consume(s);\n"
            "    println!(\"{}\", s);\n"
            "}\n"
        )
    }

    ex_result = ExerciseVersion(
        exercise_version_id="rust-debug-parse-sum@1",
        exercise_id="rust-debug-parse-sum",
        skill_id="rust.errors.result",
        skill_version=1,
        version=1,
        kind=ExerciseKind.DEBUGGING,
        difficulty=2,
        expected_minutes=15,
        runner="rust",
        entry_command_template="rust_blackbox",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Sum valid integers separated by spaces, ignoring invalid tokens.",
        file_allowlist=["main.rs"],
        public_tests=[{"name": "nums", "input_json": "1 2 3\n", "expected_json": 6}],
        protected_tests=[{"name": "mixed", "input_json": "4 bad 6\n", "expected_json": 10}],
        fixture_hash="f-rs-2",
        test_hash="t-rs-2",
        rubric_hash="r-rs-2",
    )
    good_result = {
        "main.rs": (
            "use std::io::{self, Read};\n"
            "fn main() {\n"
            "    let mut buf = String::new();\n"
            "    io::stdin().read_to_string(&mut buf).unwrap();\n"
            "    let total: i64 = buf.split_whitespace().filter_map(|t| t.parse::<i64>().ok()).sum();\n"
            "    println!(\"{}\", total);\n"
            "}\n"
        )
    }
    bad_logic_result = {
        "main.rs": (
            "fn main() {\n"
            "    println!(\"0\");\n"
            "}\n"
        )
    }
    return [
        (ex_borrow, good_borrow, bad_compile_borrow),
        (ex_result, good_result, bad_logic_result),
    ]


def test_a23_postgres_rls_pack_fixture_and_two_user_contract() -> None:
    """A23: Backend RLS exercise defines alice/bob tests, RLS enablement, and owner-only SQL policies."""
    rls_ex, good_sql, bad_sql = _rls_exercise()

    assert rls_ex.runner == "postgres-rls"
    assert rls_ex.entry_command_template == "postgres_rls"
    assert rls_ex.verification_kind == VerificationKind.VERIFIED_EXECUTION

    all_cases = [*rls_ex.public_tests, *rls_ex.protected_tests]
    actors = {json.loads(c["input_json"])["actor"] for c in all_cases}
    assert {"alice", "bob"}.issubset(actors)
    assert any(json.loads(c["expected_json"]).get("allowed") is False for c in all_cases)

    assert "ENABLE ROW LEVEL SECURITY" in good_sql["policy.sql"].upper()
    for verb in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert f"FOR {verb}" in good_sql["policy.sql"].upper()
    assert "USING (true)" in bad_sql["policy.sql"]


def test_a24_simulated_labels_vs_real_pypdfium2_execution() -> None:
    """A24: AWS & PDFium simulator exercises carry explicit simulation labels; pypdfium2 reads sample.pdf."""
    root = _repo_root()

    aws_sim = ExerciseVersion(
        exercise_version_id="aws-debug-s3-denied@1",
        exercise_id="aws-debug-s3-denied",
        skill_id="aws.iam.policies",
        skill_version=1,
        version=1,
        kind=ExerciseKind.DEBUGGING,
        difficulty=2,
        expected_minutes=15,
        runner="aws-sim",
        entry_command_template="aws_sim",
        verification_kind=VerificationKind.SIMULATED_ENVIRONMENT,
        simulation_label="Simulated AWS IAM & S3 fixture environment (not live AWS)",
        prompt="Fix S3 read policy in simulator.",
        file_allowlist=["solution.py"],
        fixture_hash="f-aws",
        test_hash="t-aws",
        rubric_hash="r-aws",
    )
    pdf_sim = ExerciseVersion(
        exercise_version_id="pdfium-debug-sim-lifecycle@1",
        exercise_id="pdfium-debug-sim-lifecycle",
        skill_id="pdfium.handles.lifecycle",
        skill_version=1,
        version=1,
        kind=ExerciseKind.DEBUGGING,
        difficulty=3,
        expected_minutes=20,
        runner="pdfium-sim",
        entry_command_template="pdfium_sim",
        verification_kind=VerificationKind.SIMULATED_ENVIRONMENT,
        simulation_label="Simulated PDFium handle-lifecycle sandbox (not native libpdfium)",
        prompt="Release page handles in simulator.",
        file_allowlist=["solution.py"],
        fixture_hash="f-psim",
        test_hash="t-psim",
        rubric_hash="r-psim",
    )
    pdf_real = ExerciseVersion(
        exercise_version_id="pdfium-impl-real-pypdfium2@1",
        exercise_id="pdfium-impl-real-pypdfium2",
        skill_id="pdfium.handles.real",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=3,
        expected_minutes=20,
        runner="pdfium-real",
        entry_command_template="pdfium_real",
        verification_kind=VerificationKind.REAL_LIBRARY_EXECUTION,
        simulation_label=None,
        prompt="Inspect sample.pdf with pypdfium2.",
        file_allowlist=["solution.py"],
        fixture_hash="f-preal",
        test_hash="t-preal",
        rubric_hash="r-preal",
    )

    for sim_ex in (aws_sim, pdf_sim):
        assert sim_ex.verification_kind == VerificationKind.SIMULATED_ENVIRONMENT
        assert sim_ex.simulation_label and "Simulated" in sim_ex.simulation_label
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


def test_a25_rust_solutions_compile_and_verify_negative_mutations() -> None:
    """A25: Rust solutions compile cleanly with rustc --edition 2021 and pass blackbox tests; negatives fail."""
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("BLOCKED: rustc compiler is not available in PATH")

    compiled_bad = 0
    compile_failed_bad = 0
    for ex, good_files, bad_files in _rust_exercises():
        assert ex.entry_command_template == "rust_blackbox"
        assert ex.verification_kind == VerificationKind.VERIFIED_EXECUTION
        with tempfile.TemporaryDirectory() as tmp:
            sol_src = Path(tmp) / "good.rs"
            neg_src = Path(tmp) / "bad.rs"
            sol_src.write_text(good_files["main.rs"], encoding="utf-8")
            neg_src.write_text(bad_files["main.rs"], encoding="utf-8")

            sol_bin = Path(tmp) / "sol_bin"
            subprocess.run(
                [rustc, "--edition", "2021", "-O", str(sol_src), "-o", str(sol_bin)],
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
                assert proc.stdout.strip() == str(case["expected_json"]).strip()

            neg_bin = Path(tmp) / "neg_bin"
            comp = subprocess.run(
                [rustc, "--edition", "2021", str(neg_src), "-o", str(neg_bin)],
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
                    if proc.returncode != 0 or proc.stdout.strip() != str(case["expected_json"]).strip():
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

    train_ts = [r["timestamp"] for r in rows[: res1.train_count]]
    test_ts = [r["timestamp"] for r in rows[res1.train_count :]]
    assert max(train_ts) <= min(test_ts)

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

    assert res1.models["logistic_regression"].accuracy > res1.models["constant_rate"].accuracy
    assert res1.models["bkt_baseline"].brier_score < res1.models["constant_rate"].brier_score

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
def test_docker_quarantine_inline_agent_exercises() -> None:
    """Validate inline Python, Rust, and Postgres RLS exercises via real Docker quarantine without packs."""
    cfg = RunnerConfig()
    status = check_isolation(cfg)
    if not status.available:
        pytest.skip(f"BLOCKED: {status.reason}")

    root = _repo_root()
    controller = TrustedTestController(fixtures_dir=root / "content" / "fixtures")

    py_ex = ExerciseVersion(
        exercise_version_id="py-inline-dup@1",
        exercise_id="py-inline-dup",
        skill_id="python.algos.dup",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=2,
        expected_minutes=15,
        runner="python",
        entry_command_template="python_blackbox",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        prompt="Return first duplicate value or None.",
        file_allowlist=["solution.py"],
        public_tests=[{"id": "p1", "input_json": {"values": [1, 2, 1]}, "expected_json": 1}],
        protected_tests=[{"id": "h1", "input_json": {"values": [4, 5, 6]}, "expected_json": None}],
        reference_solution={
            "solution.py": (
                "def solve(data):\n"
                "    seen = set()\n"
                "    for v in data['values']:\n"
                "        if v in seen:\n"
                "            return v\n"
                "        seen.add(v)\n"
                "    return None\n"
            )
        },
        fixture_hash="f-py",
        test_hash="t-py",
        rubric_hash="r-py",
    )
    py_bad = {"solution.py": "def solve(data):\n    return -1\n"}

    rls_ex, rls_good, rls_bad = _rls_exercise()
    rust_ex, rust_good, rust_bad = _rust_exercises()[0]

    for ex, sol, neg in [(py_ex, py_ex.reference_solution, py_bad), (rls_ex, rls_good, rls_bad), (rust_ex, rust_good, rust_bad)]:
        report = validate_exercise_quarantine(
            ex,
            None,
            controller,
            config=cfg,
            solution_files=sol,
            negative_solution_files=neg,
        )
        assert report.passed is True
        assert report.solution_run_outcome == RunOutcome.PASSED
        assert report.negative_run_outcome in (
            RunOutcome.FAILED_ASSERTIONS,
            RunOutcome.COMPILE_ERROR,
            RunOutcome.RUNTIME_ERROR,
        )
