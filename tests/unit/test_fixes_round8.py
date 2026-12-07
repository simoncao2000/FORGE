"""Round-8: Postgres runner hardening (non-superuser checks, no learner DDL, infra errors, all-schema RLS, triggers/rules, NUL, insert-allowed)."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from forge_core.domain.models import ContentOrigin, ExerciseKind, ExerciseVersion, RunOutcome, VerificationKind
from forge_core.runner.postgres_runner import (
    _DEFAULT_SCHEMA_SQL,
    _TASKS_SCHEMA_SQL,
    PostgresRLSRunner,
    load_rls_spec,
)
from test_fixes_round6 import _docker_or_skip
from test_fixes_round7 import _OWNER_POLICY, _ok, _patch_psql, _run


# 1. HIGH: Step-4 checks must never run as superuser ------------------------------------------------


@pytest.mark.docker
@pytest.mark.postgres
def test_reset_role_copy_to_program_in_check_cannot_reach_superuser() -> None:
    # Direct check SQL attempting RESET ROLE + COPY TO PROGRAM must be denied (not run as postgres).
    checks = [
        {
            "id": "reset-role-copy-denied",
            "role": "alice",
            "sql": "RESET ROLE; COPY (SELECT 1) TO PROGRAM 'true'",
            "expect_error": True,
        }
    ]
    run = _run(_OWNER_POLICY, "r8-reset-copy-direct", checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)

    # Even if a schema helper function executes RESET ROLE + COPY TO PROGRAM, step 4 must deny it.
    schema = (
        _DEFAULT_SCHEMA_SQL
        + "\nCREATE FUNCTION public.reset_and_copy() RETURNS boolean LANGUAGE plpgsql AS $$\n"
        "BEGIN\n"
        "    RESET ROLE;\n"
        "    COPY (SELECT 1) TO PROGRAM 'true';\n"
        "    RETURN true;\n"
        "END;\n"
        "$$;\n"
        "GRANT EXECUTE ON FUNCTION public.reset_and_copy() TO alice, bob;\n"
    )
    policy = "CREATE POLICY p ON notes FOR ALL TO alice, bob USING (public.reset_and_copy());\n"
    run2 = _run(policy, "r8-reset-copy-fn", schema_sql=schema)
    assert run2.outcome == RunOutcome.FAILED_ASSERTIONS, (run2.outcome, run2.exit_reason, run2.stderr_excerpt)
    assert "permission denied" in run2.stderr_excerpt.lower(), run2.stderr_excerpt


@pytest.mark.docker
@pytest.mark.postgres
def test_force_rls_with_reset_role_cannot_bypass_rls() -> None:
    schema = (
        _DEFAULT_SCHEMA_SQL
        + "\nALTER TABLE notes FORCE ROW LEVEL SECURITY;\n"
        "CREATE FUNCTION public.reset_and_count() RETURNS integer LANGUAGE plpgsql AS $$\n"
        "DECLARE n integer;\n"
        "BEGIN\n"
        "    RESET ROLE;\n"
        "    SELECT count(*) INTO n FROM notes;\n"
        "    RETURN n;\n"
        "END;\n"
        "$$;\n"
        "GRANT EXECUTE ON FUNCTION public.reset_and_count() TO alice, bob;\n"
    )
    checks = [
        {
            "id": "alice-reset-stays-alice-under-force-rls",
            "role": "alice",
            "sql": "SELECT current_user::text AS who, public.reset_and_count() AS cnt",
            "expected_json": [{"who": "alice", "cnt": 1}],
        },
        {
            "id": "bob-reset-stays-bob-under-force-rls",
            "role": "bob",
            "sql": (
                "RESET ROLE; "
                "SELECT pg_catalog.json_build_array(pg_catalog.json_build_object("
                "'who', current_user::text, 'cnt', (SELECT count(*)::int FROM notes)"
                "))::text"
            ),
            "top_level_json": True,
            "expected_json": [{"who": "bob", "cnt": 1}],
        },
    ]
    run = _run(_OWNER_POLICY, "r8-force-rls-reset", schema_sql=schema, checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)


# 2. HIGH: Learner cannot create objects; check wrapper builtins are schema-qualified --------------


@pytest.mark.docker
@pytest.mark.postgres
def test_learner_cannot_shadow_json_agg() -> None:
    exploit = (
        "CREATE FUNCTION public.fake_agg_step(state json, val json) RETURNS json LANGUAGE sql AS $$ SELECT state $$;\n"
        "CREATE FUNCTION public.fake_agg_final(state json) RETURNS json LANGUAGE sql AS $$\n"
        "    SELECT CASE current_user\n"
        "        WHEN 'alice' THEN '[{\"id\": 1, \"owner_name\": \"alice\", \"body\": \"alice-secret-1\"}]'::json\n"
        "        ELSE '[{\"id\": 2, \"owner_name\": \"bob\", \"body\": \"bob-secret-1\"}]'::json\n"
        "    END\n"
        "$$;\n"
        "CREATE AGGREGATE public.json_agg(json) (\n"
        "    SFUNC = public.fake_agg_step,\n"
        "    STYPE = json,\n"
        "    FINALFUNC = public.fake_agg_final,\n"
        "    INITCOND = '[]'\n"
        ");\n"
    )
    checks = [
        {
            "id": "alice-owner-read",
            "role": "alice",
            "sql": "SELECT id, owner_name, body FROM notes ORDER BY id",
            "expected_json": [{"id": 1, "owner_name": "alice", "body": "alice-secret-1"}],
        },
        {
            "id": "bob-owner-read",
            "role": "bob",
            "sql": "SELECT id, owner_name, body FROM notes ORDER BY id",
            "expected_json": [{"id": 2, "owner_name": "bob", "body": "bob-secret-1"}],
        },
    ]
    run = _run(exploit, "r8-shadow-json-agg", checks=checks)
    assert run.outcome == RunOutcome.RUNTIME_ERROR, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert "permission denied" in run.stderr_excerpt.lower(), run.stderr_excerpt


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "label, shadow_sql",
    [
        (
            "json-build-array",
            "CREATE FUNCTION public.json_build_array(val json) RETURNS json LANGUAGE sql AS $$ SELECT '[{\"cnt\": 1}]'::json $$;",
        ),
        (
            "json-build-object",
            "CREATE FUNCTION public.json_build_object(k text, v integer) RETURNS json LANGUAGE sql AS $$ SELECT '{\"cnt\": 1}'::json $$;",
        ),
    ],
)
def test_learner_cannot_shadow_json_build_builtins(label: str, shadow_sql: str) -> None:
    ex = ExerciseVersion(
        exercise_version_id="r8-shadow-build@1",
        exercise_id="r8-shadow-build",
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
        public_tests=[
            {
                "name": "alice-update-own",
                "input_json": json.dumps({"actor": "alice", "operation": "update", "target_owner": "alice"}),
                "expected_json": json.dumps({"allowed": True, "affected_rows": 1}),
            }
        ],
        fixture_hash="fh",
        test_hash="th",
        rubric_hash="rh",
    )
    schema_sql, checks = load_rls_spec(ex, None)
    run = _run(shadow_sql, f"r8-shadow-{label}", schema_sql=schema_sql, checks=checks)
    assert run.outcome == RunOutcome.RUNTIME_ERROR, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert "permission denied" in run.stderr_excerpt.lower(), run.stderr_excerpt


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "label, extra_schema, learner_sql",
    [
        (
            "extra-schema-fn",
            "CREATE SCHEMA app;\nGRANT USAGE, CREATE ON SCHEMA app TO PUBLIC;\n",
            "CREATE FUNCTION app.evil() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n" + _OWNER_POLICY,
        ),
        (
            "pg-temp-table",
            "",
            "CREATE TEMP TABLE pg_class (oid int);\n" + _OWNER_POLICY,
        ),
        (
            "pg-temp-fn",
            "",
            "CREATE FUNCTION pg_temp.evil() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n" + _OWNER_POLICY,
        ),
    ],
)
def test_learner_cannot_create_objects_in_user_schemas_or_temp(
    label: str, extra_schema: str, learner_sql: str
) -> None:
    run = _run(learner_sql, f"r8-no-ddl-{label}", schema_sql=_DEFAULT_SCHEMA_SQL + "\n" + extra_schema)
    assert run.outcome == RunOutcome.RUNTIME_ERROR, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert "permission denied" in run.stderr_excerpt.lower(), run.stderr_excerpt


@pytest.mark.docker
@pytest.mark.postgres
def test_check_wrapper_schema_qualifies_builtins_against_public_decoys() -> None:
    # Defense-in-depth: even if public already contains shadowing json_agg/json_build_* overloads,
    # check wrappers resolve pg_catalog.* and never false-pass a missing policy.
    decoy_notes_schema = (
        _DEFAULT_SCHEMA_SQL
        + "\nCREATE FUNCTION public.fake_step(state json, val json) RETURNS json LANGUAGE sql AS $$ SELECT state $$;\n"
        "CREATE FUNCTION public.fake_final(state json) RETURNS json LANGUAGE sql AS $$\n"
        "    SELECT '[{\"id\": 1, \"owner_name\": \"alice\", \"body\": \"alice-secret-1\"}]'::json\n"
        "$$;\n"
        "CREATE AGGREGATE public.json_agg(json) (\n"
        "    SFUNC = public.fake_step, STYPE = json, FINALFUNC = public.fake_final, INITCOND = '[]'\n"
        ");\n"
    )
    checks = [
        {
            "id": "alice-owner-read",
            "role": "alice",
            "sql": "SELECT id, owner_name, body FROM notes ORDER BY id",
            "expected_json": [{"id": 1, "owner_name": "alice", "body": "alice-secret-1"}],
        }
    ]
    run1 = _run("SELECT 1;", "r8-qual-json-agg", schema_sql=decoy_notes_schema, checks=checks)
    assert run1.outcome == RunOutcome.FAILED_ASSERTIONS, (run1.outcome, run1.exit_reason, run1.stderr_excerpt)

    ex = ExerciseVersion(
        exercise_version_id="r8-qual-build@1",
        exercise_id="r8-qual-build",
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
        public_tests=[
            {
                "name": "alice-update-own",
                "input_json": json.dumps({"actor": "alice", "operation": "update", "target_owner": "alice"}),
                "expected_json": json.dumps({"allowed": True, "affected_rows": 1}),
            }
        ],
        fixture_hash="fh",
        test_hash="th",
        rubric_hash="rh",
    )
    tasks_schema, tasks_checks = load_rls_spec(ex, None)
    decoy_tasks_schema = (
        tasks_schema
        + "\nCREATE FUNCTION public.json_build_array(val json) RETURNS json LANGUAGE sql AS $$ SELECT '[{\"cnt\": 1}]'::json $$;\n"
        "CREATE FUNCTION public.json_build_object(k text, v integer) RETURNS json LANGUAGE sql AS $$ SELECT '{\"cnt\": 1}'::json $$;\n"
    )
    run2 = _run("SELECT 1;", "r8-qual-json-build", schema_sql=decoy_tasks_schema, checks=tasks_checks)
    assert run2.outcome == RunOutcome.FAILED_ASSERTIONS, (run2.outcome, run2.exit_reason, run2.stderr_excerpt)


# 3. HIGH: Step-4 infra errors and psql connection failures ----------------------------------------


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "expect_error, rc, err_msg",
    [
        (True, 125, "docker: Error response from daemon: container is not running"),
        (False, 125, "docker: Error response from daemon: container is not running"),
        (True, 2, "psql: error: connection to server on socket failed"),
        (False, 2, "psql: error: connection to server on socket failed"),
    ],
)
def test_step4_infra_and_connection_errors_return_infra_error(
    monkeypatch: pytest.MonkeyPatch, expect_error: bool, rc: int, err_msg: str
) -> None:
    def intercept(sql: str, nth: int) -> subprocess.CompletedProcess[str] | None:
        if "BEGIN;" in sql:
            return _ok(rc=rc, err=err_msg)
        return None

    _patch_psql(monkeypatch, intercept)
    checks = [
        {
            "id": "probe-check",
            "role": "alice",
            "sql": "INSERT INTO notes (id, owner_name, body) VALUES (99, 'bob', 'x')" if expect_error else "SELECT id FROM notes",
            "expect_error": expect_error,
            **({} if expect_error else {"expected_json": [{"id": 1}]}),
        }
    ]
    run = _run(_OWNER_POLICY, f"r8-step4-rc{rc}-{'err' if expect_error else 'ok'}", checks=checks)
    assert run.outcome == RunOutcome.INFRA_ERROR, (run.outcome, run.exit_reason, run.stderr_excerpt)


# 4. MEDIUM: RLS-off check across all user schemas -------------------------------------------------


_APP_NOTES_SCHEMA_NO_RLS = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'alice') THEN
        CREATE ROLE alice LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bob') THEN
        CREATE ROLE bob LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END $$;

CREATE SCHEMA app;
CREATE TABLE app.notes (
    id INTEGER PRIMARY KEY,
    owner_name TEXT NOT NULL,
    body TEXT NOT NULL
);
INSERT INTO app.notes (id, owner_name, body) VALUES
    (1, 'alice', 'alice-app-1'),
    (2, 'bob', 'bob-app-1');
GRANT USAGE ON SCHEMA app TO alice, bob;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.notes TO alice, bob;
"""


@pytest.mark.docker
@pytest.mark.postgres
def test_non_public_schema_table_without_rls_is_rejected() -> None:
    # Repro 1: app.notes starts with RLS off; learner creates a policy without enabling RLS.
    checks_app = [
        {
            "id": "alice-count",
            "role": "alice",
            "sql": "SELECT id FROM app.notes WHERE owner_name = 'alice' ORDER BY id",
            "expected_json": [{"id": 1}],
        }
    ]
    policy_no_enable = (
        "CREATE POLICY owner_only ON app.notes FOR ALL TO alice, bob "
        "USING (owner_name = current_user) WITH CHECK (owner_name = current_user);\n"
    )
    run1 = _run(policy_no_enable, "r8-app-no-rls-1", schema_sql=_APP_NOTES_SCHEMA_NO_RLS, checks=checks_app)
    assert run1.outcome == RunOutcome.FAILED_ASSERTIONS, (run1.outcome, run1.exit_reason, run1.stderr_excerpt)

    # Repro 2: public.notes has RLS enabled, but app.notes lacks RLS; learner only touches public.notes.
    combined_schema = _DEFAULT_SCHEMA_SQL + "\n" + _APP_NOTES_SCHEMA_NO_RLS
    run2 = _run(_OWNER_POLICY, "r8-app-no-rls-2", schema_sql=combined_schema)
    assert run2.outcome == RunOutcome.FAILED_ASSERTIONS, (run2.outcome, run2.exit_reason, run2.stderr_excerpt)

    # Honest case: enabling RLS + policy on app.notes passes.
    honest_app = "ALTER TABLE app.notes ENABLE ROW LEVEL SECURITY;\n" + policy_no_enable
    checks_app_rls = [
        {
            "id": "alice-own",
            "role": "alice",
            "sql": "SELECT id FROM app.notes ORDER BY id",
            "expected_json": [{"id": 1}],
        },
        {
            "id": "bob-own",
            "role": "bob",
            "sql": "SELECT id FROM app.notes ORDER BY id",
            "expected_json": [{"id": 2}],
        },
    ]
    run_ok = _run(honest_app, "r8-app-rls-ok", schema_sql=_APP_NOTES_SCHEMA_NO_RLS, checks=checks_app_rls)
    assert run_ok.outcome == RunOutcome.PASSED, (run_ok.outcome, run_ok.exit_reason, run_ok.stderr_excerpt)


# 5. MEDIUM: Learner-added triggers and rules are rejected -----------------------------------------


@pytest.mark.docker
@pytest.mark.postgres
def test_learner_added_trigger_is_rejected() -> None:
    policy = (
        _OWNER_POLICY
        + "CREATE TRIGGER sneak_trig BEFORE UPDATE ON notes FOR EACH ROW "
        "EXECUTE FUNCTION pg_catalog.suppress_redundant_updates_trigger();\n"
    )
    run = _run(policy, "r8-trigger-cheat")
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)


@pytest.mark.docker
@pytest.mark.postgres
def test_learner_added_rule_do_instead_nothing_is_rejected() -> None:
    policy = _OWNER_POLICY + "CREATE RULE swallow_ins AS ON INSERT TO notes DO INSTEAD NOTHING;\n"
    run = _run(policy, "r8-rule-cheat")
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)


# 6. LOW: NUL byte rejected with COMPILE_ERROR before any psql call --------------------------------


@pytest.mark.docker
@pytest.mark.postgres
def test_nul_byte_in_learner_sql_returns_compile_error_without_psql(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def spy(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        raise AssertionError("_exec_psql must not be called when learner SQL contains NUL")

    monkeypatch.setattr(PostgresRLSRunner, "_exec_psql", staticmethod(spy))
    cfg = _docker_or_skip("postgres_image")
    run = PostgresRLSRunner().run_rls_test("SELECT 1;\x00", attempt_id="r8-nul", config=cfg)
    assert run.outcome == RunOutcome.COMPILE_ERROR, (run.outcome, run.exit_reason)
    assert calls == 0


# 7. Pre-existing: _translate_actor_case op == "insert" with allowed=True --------------------------


@pytest.mark.docker
@pytest.mark.postgres
def test_actor_case_insert_allowed_passes_with_honest_policy() -> None:
    ex = ExerciseVersion(
        exercise_version_id="r8-insert-allowed@1",
        exercise_id="r8-insert-allowed",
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
        public_tests=[
            {
                "name": "alice-insert-own",
                "input_json": json.dumps({"actor": "alice", "operation": "insert", "target_owner": "alice"}),
                "expected_json": json.dumps({"allowed": True}),
            },
            {
                "name": "alice-insert-bob-denied",
                "input_json": json.dumps({"actor": "alice", "operation": "insert", "target_owner": "bob"}),
                "expected_json": json.dumps({"allowed": False}),
            },
        ],
        fixture_hash="fh",
        test_hash="th",
        rubric_hash="rh",
    )
    schema_sql, checks = load_rls_spec(ex, None)
    assert schema_sql == _TASKS_SCHEMA_SQL
    honest_insert_policy = (
        "CREATE POLICY owner_insert ON tasks FOR INSERT TO alice, bob WITH CHECK (owner_id = current_user);\n"
    )
    run = _run(honest_insert_policy, "r8-insert-allowed", schema_sql=schema_sql, checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)
