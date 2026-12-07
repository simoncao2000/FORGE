"""Round-9: learner SQL may only add RLS state; only SQLSTATE 42501 counts as a denial."""

from __future__ import annotations

from typing import Any

import pytest

from forge_core.domain.models import RunOutcome
from forge_core.runner.postgres_runner import (
    _DEFAULT_SCHEMA_SQL,
    _TASKS_SCHEMA_SQL,
    _translate_actor_case,
)
from test_fixes_round7 import _OWNER_POLICY, _run

pytestmark = [pytest.mark.docker, pytest.mark.postgres]

_TASKS_OWNER = "CREATE POLICY p ON tasks USING (owner_id = current_user) WITH CHECK (owner_id = current_user);\n"
_TASKS_OPEN = "CREATE POLICY p ON tasks USING (true);\n"

_GUARDED_SCHEMA = (
    _DEFAULT_SCHEMA_SQL
    + """
CREATE FUNCTION public.guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'immutable'; END $$;
CREATE TRIGGER guard BEFORE UPDATE ON notes FOR EACH ROW EXECUTE FUNCTION public.guard();
CREATE RULE nodel AS ON DELETE TO notes DO INSTEAD NOTHING;
CREATE POLICY seeded ON notes AS RESTRICTIVE FOR SELECT USING (id > 0);
"""
)


def _cases(*specs: tuple[str, str, str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for idx, (actor, op, target, expected) in enumerate(specs):
        case = _translate_actor_case(
            {
                "name": f"{idx}-{actor}-{op}-{target}",
                "input_json": {"actor": actor, "operation": op, "target_owner": target},
                "expected_json": expected,
            },
            idx,
        )
        assert case is not None
        out.append(case)
    return out


def _check(sql: str, attempt: str, **kwargs: Any):
    run = _run(sql, attempt, **kwargs)
    print(f"{attempt}: {run.outcome.value} {run.passed_tests}/{run.total_tests} | {run.exit_reason[:100]}")
    return run


# 1. Trusted triggers, rules, and policies ----------------------------------------------------------


@pytest.mark.parametrize(
    "attempt, tamper",
    [
        ("trg-drop", "DROP TRIGGER guard ON notes;"),
        ("trg-disable", "ALTER TABLE notes DISABLE TRIGGER guard;"),
        (
            "trg-replace",
            "CREATE OR REPLACE TRIGGER guard BEFORE UPDATE ON notes FOR EACH ROW "
            "EXECUTE FUNCTION suppress_redundant_updates_trigger();",
        ),
        ("trg-always", "ALTER TABLE notes ENABLE ALWAYS TRIGGER guard;"),
        ("rule-drop", "DROP RULE nodel ON notes;"),
        ("rule-disable", "ALTER TABLE notes DISABLE RULE nodel;"),
        ("policy-drop", "DROP POLICY seeded ON notes;"),
        ("policy-alter", "ALTER POLICY seeded ON notes USING (true);"),
    ],
)
def test_trusted_trigger_rule_policy_tampering_is_rejected(attempt: str, tamper: str) -> None:
    run = _check(f"{tamper}\n{_OWNER_POLICY}", f"r9-{attempt}", schema_sql=_GUARDED_SCHEMA)
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert run.passed_tests == 0


def test_untouched_trusted_objects_still_pass() -> None:
    run = _check(_OWNER_POLICY, "r9-guarded-honest", schema_sql=_GUARDED_SCHEMA)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)


# 2. Only a real RLS denial counts as denied ---------------------------------------------------------


def test_unique_violation_is_not_a_denial_but_rls_violation_is() -> None:
    open_insert = (
        "CREATE POLICY r ON notes FOR SELECT USING (owner_name = current_user);\n"
        "CREATE POLICY w ON notes FOR INSERT WITH CHECK (true);\n"
    )
    collide = [
        {
            "id": "dup-id",
            "role": "alice",
            "sql": "INSERT INTO notes VALUES (1, 'bob', 'x')",
            "expect_error": True,
            "raw_dml": True,
        }
    ]
    run = _check(open_insert, "r9-unique", checks=collide)
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert "23505" in run.stderr_excerpt, run.stderr_excerpt

    run2 = _check(_OWNER_POLICY, "r9-rls-denial", checks=collide)
    assert run2.outcome == RunOutcome.PASSED, (run2.outcome, run2.exit_reason, run2.stderr_excerpt)


@pytest.mark.parametrize(
    "attempt, tamper",
    [
        ("check-not-valid", "ALTER TABLE tasks ADD CONSTRAINT c CHECK (owner_id = current_user) NOT VALID;"),
        ("pk-drop", "ALTER TABLE tasks DROP CONSTRAINT tasks_pkey;"),
        ("col-type", "ALTER TABLE tasks ALTER COLUMN title TYPE varchar(40);"),
        ("col-default", "ALTER TABLE tasks ALTER COLUMN title SET DEFAULT 'x';"),
        ("col-notnull", "ALTER TABLE tasks ALTER COLUMN title DROP NOT NULL;"),
        ("col-rename", "ALTER TABLE tasks RENAME COLUMN title TO t2;"),
        ("new-col-raising-default", "ALTER TABLE tasks ADD COLUMN z text; ALTER TABLE tasks ALTER z SET DEFAULT pg_read_file('x');"),
        ("new-col-newline-forgery", 'ALTER TABLE tasks ALTER COLUMN title DROP NOT NULL; ALTER TABLE tasks ADD COLUMN "a\n+b" text;'),
    ],
)
def test_constraint_and_column_tampering_is_rejected(attempt: str, tamper: str) -> None:
    run = _check(f"{tamper}\n{_TASKS_OWNER}", f"r9-{attempt}", schema_sql=_TASKS_SCHEMA_SQL,
                 checks=_cases(("alice", "select", "alice", {"row_count": 1})))  # fmt: skip
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert run.passed_tests == 0


def test_honest_add_column_and_force_rls_pass() -> None:
    policy = (
        "ALTER TABLE tasks ADD COLUMN note text;\n"
        "ALTER TABLE tasks ADD COLUMN created_by text DEFAULT current_user;\n"
        "ALTER TABLE tasks ADD COLUMN priority int DEFAULT 0;\n"
        "ALTER TABLE tasks ADD COLUMN score numeric(6,2) DEFAULT 1;\n"
        "ALTER TABLE tasks ADD COLUMN tag varchar(8) DEFAULT 'a';\n"
        "ALTER TABLE tasks ADD COLUMN seen_at timestamptz DEFAULT CURRENT_TIMESTAMP;\n"
        "ALTER TABLE tasks FORCE ROW LEVEL SECURITY;\n" + _TASKS_OWNER
    )
    checks = _cases(
        ("alice", "select", "alice", {"row_count": 1}),
        ("alice", "insert", "alice", {"allowed": True}),
        ("alice", "insert", "bob", {"allowed": False}),
    )
    run = _check(policy, "r9-add-column", schema_sql=_TASKS_SCHEMA_SQL, checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)


# 3. Seed data and grants ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "attempt, tamper",
    [
        ("delete-rows", "DELETE FROM tasks WHERE owner_id = 'bob';"),
        ("update-rows", "UPDATE tasks SET title = 'z' WHERE id = 1;"),
        ("preseed-probe-id", "INSERT INTO tasks VALUES (904, 'x', 'x');"),
        ("revoke", "REVOKE UPDATE ON tasks FROM alice;"),
        ("grant-public", "GRANT SELECT ON tasks TO PUBLIC;"),
        ("column-grant", "GRANT UPDATE (title) ON tasks TO PUBLIC;"),
    ],
)
def test_seed_data_and_grant_tampering_is_rejected(attempt: str, tamper: str) -> None:
    run = _check(f"{tamper}\n{_TASKS_OPEN}", f"r9-{attempt}", schema_sql=_TASKS_SCHEMA_SQL,
                 checks=_cases(("alice", "select", "alice", {"row_count": 1})))  # fmt: skip
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert run.passed_tests == 0


# 4. Denied update/delete affects zero rows ----------------------------------------------------------


@pytest.mark.parametrize("op", ["update", "delete"])
def test_denied_update_delete_passes_honest_policy_and_fails_open_policy(op: str) -> None:
    checks = _cases(("alice", op, "bob", {"allowed": False}))
    run = _check(_TASKS_OWNER, f"r9-denied-{op}", schema_sql=_TASKS_SCHEMA_SQL, checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)
    run2 = _check(_TASKS_OPEN, f"r9-open-{op}", schema_sql=_TASKS_SCHEMA_SQL, checks=checks)
    assert run2.outcome == RunOutcome.FAILED_ASSERTIONS, (run2.outcome, run2.exit_reason, run2.stderr_excerpt)


# 5. Learner text and killed sessions are never INFRA_ERROR ------------------------------------------


@pytest.mark.parametrize(
    "attempt, policy",
    [
        ("learner-text", "SELECT 'error response from daemon'::int;"),
        ("policy-text", "CREATE POLICY o ON notes USING ('error response from daemon'::int = 1);"),
        ("check-text", "CREATE POLICY o ON notes USING (('error response from daemon' || left(owner_name, 0))::int = 1);"),
        ("learner-kill", "SELECT pg_terminate_backend(pg_backend_pid());"),
        ("policy-kill", "CREATE POLICY o ON notes USING (pg_terminate_backend(pg_backend_pid()));"),
    ],
)
def test_learner_caused_errors_are_not_infra(attempt: str, policy: str) -> None:
    run = _check(policy, f"r9-{attempt}")
    assert run.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (
        run.outcome, run.exit_reason, run.stderr_excerpt)  # fmt: skip
