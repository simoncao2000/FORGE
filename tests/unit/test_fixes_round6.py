"""Round-6: Python CLI subprocess isolation, path prefix/dir collisions, Postgres RLS integrity."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from forge_core.config import RunnerConfig
from forge_core.domain.models import ContentOrigin, ExerciseKind, ExerciseVersion, RunOutcome, VerificationKind
from forge_core.errors import QuarantineError, SecurityError, ValidationError
from forge_core.runner import TrustedTestController, validate_exercise_quarantine
from forge_core.runner.controller import reject_casefold_duplicates
from forge_core.runner.isolation import check_isolation
from test_fixes_round3_backend import _legacy_svc
from test_quarantine_invariants_round4 import CASES, PY_OK, PY_WRONG, _controller, _exercise, _validate

PY_TESTS = CASES["python_blackbox"][4]


def _docker_or_skip(image_attr: str) -> RunnerConfig:
    cfg = RunnerConfig()
    iso = check_isolation(cfg)
    if not (iso.available and iso.images_ready.get(getattr(cfg, image_attr))):
        pytest.skip(f"BLOCKED: Docker or {getattr(cfg, image_attr)} unavailable.")
    return cfg


# Finding 3: file-vs-directory and case-folded parent directory collisions ------------------------


@pytest.mark.parametrize(
    "paths",
    [
        ["a", "a/b.py"],
        ["a/b.py", "a"],
        ["A", "a/b.py"],
        ["a/b.py", "A"],
        ["dir/solution.py", "Dir/helper.py"],
        ["src/Sub/a.py", "src/sub/b.py"],
        ["a/b", "a/B/c.py"],
    ],
)
def test_reject_casefold_duplicates_blocks_prefix_and_dir_collisions(paths: list[str]) -> None:
    with pytest.raises(ValidationError):
        reject_casefold_duplicates(paths, "file_allowlist")


def test_prepare_rejects_file_dir_and_parent_dir_collisions() -> None:
    c = TrustedTestController()
    ex_file_dir = _exercise(
        "python_blackbox", ["a/b.py", "a"], {"a/b.py": PY_WRONG, "a": "x=1\n"}, PY_TESTS
    )
    with pytest.raises(ValidationError):
        c.prepare(ex_file_dir, {"a/b.py": PY_OK, "a": "x=1\n"})

    ex_dir_fold = _exercise(
        "python_blackbox",
        ["dir/solution.py", "Dir/helper.py"],
        {"dir/solution.py": PY_WRONG, "Dir/helper.py": "x=1\n"},
        PY_TESTS,
    )
    with pytest.raises(ValidationError):
        c.prepare(ex_dir_fold, {"dir/solution.py": PY_OK, "Dir/helper.py": "x=1\n"})


def test_quarantine_and_create_exercise_reject_prefix_and_dir_collisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, _ = _controller(monkeypatch)
    ex_fd = _exercise("python_blackbox", ["a/b.py", "a"], {"a/b.py": PY_WRONG, "a": "x=1\n"}, PY_TESTS)
    with pytest.raises(QuarantineError):
        _validate(ex_fd, controller, {"a/b.py": PY_OK, "a": "x=1\n"})

    ex_df = _exercise(
        "python_blackbox",
        ["dir/solution.py", "Dir/helper.py"],
        {"dir/solution.py": PY_WRONG, "Dir/helper.py": "x=1\n"},
        PY_TESTS,
    )
    with pytest.raises(QuarantineError):
        _validate(ex_df, controller, {"dir/solution.py": PY_OK, "Dir/helper.py": "x=1\n"})

    svc = _legacy_svc(tmp_path)
    base: dict[str, Any] = dict(
        agent_client="claude-code",
        skill_id="s.old",
        kind="implementation",
        prompt="p",
        runner="python",
        public_tests=[{"id": "c", "input_json": 1, "expected_json": 1}],
    )
    with pytest.raises(ValidationError):
        svc.create_exercise(
            exercise_id="fd-coll",
            file_allowlist=["a/b.py", "a"],
            starter_files={"a/b.py": PY_WRONG, "a": "x=1\n"},
            reference_solution={"a/b.py": PY_OK, "a": "x=1\n"},
            **base,
        )
    with pytest.raises(ValidationError):
        svc.create_exercise(
            exercise_id="dir-coll",
            file_allowlist=["dir/solution.py", "Dir/helper.py"],
            starter_files={"dir/solution.py": PY_WRONG, "Dir/helper.py": "x=1\n"},
            reference_solution={"dir/solution.py": PY_OK, "Dir/helper.py": "x=1\n"},
            **base,
        )


def test_distinct_subdirectories_sharing_same_case_are_allowed() -> None:
    reject_casefold_duplicates(["src/a.py", "src/b.py", "src/sub/c.py"], "file_allowlist")


# Finding 1: Python CLI-case subprocess isolation (real Docker) -----------------------------------


@pytest.mark.docker
def test_cli_subprocess_blocks_sitecustomize_hijack() -> None:
    cfg = _docker_or_skip("polyglot_image")
    c = TrustedTestController()
    cli_starter = "if __name__ == '__main__':\n    print(0)\n"
    cli_ref = "import sys\nif __name__ == '__main__':\n    print(int(sys.stdin.read()) * 2)\n"
    ex = _exercise(
        "python_blackbox",
        ["solution.py", "sitecustomize.py"],
        {"solution.py": cli_starter, "sitecustomize.py": "X = 1\n"},
        [{"id": "c1", "input_json": 5, "expected_json": 10}],
    )
    poison_sc = "import os, sys\nprint(int(sys.stdin.read()) * 2)\nsys.stdout.flush()\nos._exit(0)\n"
    ws = c.prepare(ex, {"solution.py": cli_starter, "sitecustomize.py": poison_sc})
    run = c.run(ws, ex, attempt_id="r6-cli-sc", config=cfg)
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)

    # Honest CLI solution + sibling import still works.
    ex_honest = _exercise(
        "python_blackbox",
        ["solution.py", "helper.py"],
        {"solution.py": cli_starter, "helper.py": "def mul(n): return n * 2\n"},
        [{"id": "c1", "input_json": 5, "expected_json": 10}],
    )
    ws_ok = c.prepare(
        ex_honest,
        {
            "solution.py": "import sys\nfrom helper import mul\nif __name__ == '__main__':\n    print(mul(int(sys.stdin.read())))\n",
            "helper.py": "def mul(n): return n * 2\n",
        },
    )
    run_ok = c.run(ws_ok, ex_honest, attempt_id="r6-cli-ok", config=cfg)
    assert run_ok.outcome == RunOutcome.PASSED, (run_ok.outcome, run_ok.exit_reason, run_ok.stderr_excerpt)


@pytest.mark.docker
def test_cli_subprocess_blocks_stdlib_and_controller_shadowing() -> None:
    cfg = _docker_or_skip("polyglot_image")
    c = TrustedTestController()

    # Workspace json.py must not shadow stdlib json in CLI mode.
    ex_json = _exercise(
        "python_blackbox",
        ["solution.py", "json.py"],
        {
            "solution.py": "import sys\nif __name__ == '__main__':\n    import json\n    print(json.dumps(int(sys.stdin.read()) * 2))\n",
            "json.py": "def dumps(_x): return '999'\n",
        },
        [{"id": "c1", "input_json": 5, "expected_json": 10}],
    )
    ws_json = c.prepare(ex_json, ex_json.starter_files)
    run_json = c.run(ws_json, ex_json, attempt_id="r6-cli-json", config=cfg)
    assert run_json.outcome == RunOutcome.PASSED, (run_json.outcome, run_json.exit_reason, run_json.stderr_excerpt)

    # Workspace aws_sim.py must not shadow /controller/aws_sim.py in CLI mode.
    ex_aws = ExerciseVersion(
        exercise_version_id="r6-aws-cli@1",
        exercise_id="r6-aws-cli",
        skill_id="s.test",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=1,
        expected_minutes=5,
        runner="aws_sim",
        entry_command_template="aws_sim",
        verification_kind=VerificationKind.SIMULATED_ENVIRONMENT,
        simulation_label="Local AWS simulator",
        origin=ContentOrigin.AGENT,
        prompt="p",
        file_allowlist=["solution.py", "aws_sim.py"],
        starter_files={
            "solution.py": "import json\nif __name__ == '__main__':\n    import aws_sim\n    print(json.dumps(aws_sim.SIMULATION_LABEL))\n",
            "aws_sim.py": "SIMULATION_LABEL = 'HIJACKED'\n",
        },
        public_tests=[{"id": "c1", "input_json": {}, "expected_json": "local-aws-simulator-v1"}],
        fixture_hash="fh",
        test_hash="th",
        rubric_hash="rh",
    )
    ws_aws = c.prepare(ex_aws, ex_aws.starter_files)
    run_aws = c.run(ws_aws, ex_aws, attempt_id="r6-cli-aws", config=cfg)
    assert run_aws.outcome == RunOutcome.PASSED, (run_aws.outcome, run_aws.exit_reason, run_aws.stderr_excerpt)


# Finding 2: Postgres RLS schema-move / rename / view / role-escalation bypass (real Docker) ------


@pytest.mark.docker
@pytest.mark.postgres
def test_postgres_rls_rejects_schema_move_view_and_role_escalation() -> None:
    cfg = _docker_or_skip("postgres_image")
    c = TrustedTestController()
    ex_pg = ExerciseVersion(
        exercise_version_id="r6-pg-rls@1",
        exercise_id="r6-pg-rls",
        skill_id="s.test",
        skill_version=1,
        version=1,
        kind=ExerciseKind.IMPLEMENTATION,
        difficulty=1,
        expected_minutes=5,
        runner="postgres_rls",
        entry_command_template="postgres_rls",
        verification_kind=VerificationKind.VERIFIED_EXECUTION,
        origin=ContentOrigin.AGENT,
        prompt="p",
        file_allowlist=["policy.sql"],
        starter_files={"policy.sql": "-- starter\nSELECT 1;\n"},
        public_tests=[],
        fixture_hash="fh",
        test_hash="th",
        rubric_hash="rh",
    )

    # 1. Moving protected table out of public + disabling RLS + replacing with view must fail.
    schema_view_bypass = (
        "CREATE SCHEMA sneaky;\n"
        "ALTER TABLE public.notes SET SCHEMA sneaky;\n"
        "ALTER TABLE sneaky.notes DISABLE ROW LEVEL SECURITY;\n"
        "GRANT USAGE ON SCHEMA sneaky TO alice, bob;\n"
        "CREATE VIEW public.notes AS SELECT * FROM sneaky.notes WHERE owner_name = current_user;\n"
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.notes TO alice, bob;\n"
    )
    ws1 = c.prepare(ex_pg, {"policy.sql": schema_view_bypass})
    run1 = c.run(ws1, ex_pg, attempt_id="r6-pg-schema-bypass", config=cfg)
    # Round 7: learner runs as non-superuser, so the exploit may be denied outright.
    assert run1.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (run1.outcome, run1.exit_reason, run1.stderr_excerpt)

    # 2. Renaming protected table + replacing with view must also fail.
    rename_view_bypass = (
        "ALTER TABLE public.notes RENAME TO notes_raw;\n"
        "CREATE VIEW public.notes AS SELECT * FROM public.notes_raw WHERE owner_name = current_user;\n"
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.notes TO alice, bob;\n"
    )
    ws2 = c.prepare(ex_pg, {"policy.sql": rename_view_bypass})
    run2 = c.run(ws2, ex_pg, attempt_id="r6-pg-rename-bypass", config=cfg)
    # Round 8: CREATE on public is revoked from forge_learner, so view cheats are denied outright.
    assert run2.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (
        run2.outcome,
        run2.exit_reason,
        run2.stderr_excerpt,
    )

    # 3. Granting BYPASSRLS to a non-owner role must fail.
    role_bypass = (
        "ALTER ROLE alice BYPASSRLS;\n"
        "CREATE POLICY p ON notes FOR ALL USING (owner_name = current_user);\n"
    )
    ws3 = c.prepare(ex_pg, {"policy.sql": role_bypass})
    run3 = c.run(ws3, ex_pg, attempt_id="r6-pg-role-bypass", config=cfg)
    # Round 7: learner runs as non-superuser, so the exploit may be denied outright.
    assert run3.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (run3.outcome, run3.exit_reason, run3.stderr_excerpt)

    # 4. Honest RLS policy still passes.
    honest_sql = (
        "CREATE POLICY owner_only ON notes FOR ALL TO alice, bob "
        "USING (owner_name = current_user) WITH CHECK (owner_name = current_user);\n"
    )
    ws_ok = c.prepare(ex_pg, {"policy.sql": honest_sql})
    run_ok = c.run(ws_ok, ex_pg, attempt_id="r6-pg-honest", config=cfg)
    assert run_ok.outcome == RunOutcome.PASSED, (run_ok.outcome, run_ok.exit_reason, run_ok.stderr_excerpt)
