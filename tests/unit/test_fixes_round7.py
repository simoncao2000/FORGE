"""Round-7: Postgres runner runs learner SQL as a non-superuser; trusted checks are immune to learner state."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

import pytest

from forge_core.domain.models import RunOutcome
from forge_core.errors import SecurityError
from forge_core.runner import validate_relative_path
from forge_core.runner.postgres_runner import _DEFAULT_SCHEMA_SQL, PostgresRLSRunner
from test_fixes_round6 import _docker_or_skip

_OWNER_POLICY = (
    "CREATE POLICY owner_only ON notes FOR ALL TO alice, bob "
    "USING (owner_name = current_user) WITH CHECK (owner_name = current_user);\n"
)
_SCHEMA_NO_RLS = _DEFAULT_SCHEMA_SQL.replace("ALTER TABLE notes ENABLE ROW LEVEL SECURITY;", "")
_RLS_QUERY_MARKER = "relrowsecurity"
_NO_RLS_COUNT_MARKER = "NOT c.relrowsecurity"


def _run(policy_sql: str, attempt_id: str, **kwargs: Any):
    cfg = _docker_or_skip("postgres_image")
    return PostgresRLSRunner().run_rls_test(policy_sql, attempt_id=attempt_id, config=cfg, **kwargs)


def _ok(rc: int = 0, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=out, stderr=err)


def _patch_psql(
    monkeypatch: pytest.MonkeyPatch,
    intercept: Callable[[str, int], subprocess.CompletedProcess[str] | None],
) -> None:
    """Delegate to the real psql unless `intercept(sql, nth_run_of_this_exact_sql)` returns a stand-in."""
    real = PostgresRLSRunner._exec_psql
    seen: dict[str, int] = {}

    def fake(container_name: str, sql_text: str, **kw: Any) -> subprocess.CompletedProcess[str]:
        seen[sql_text] = seen.get(sql_text, 0) + 1
        replacement = intercept(sql_text, seen[sql_text])
        return replacement if replacement is not None else real(container_name, sql_text, **kw)

    monkeypatch.setattr(PostgresRLSRunner, "_exec_psql", staticmethod(fake))


# Least privilege: hijack attempts (real Docker) ----------------------------------------------------


@pytest.mark.docker
@pytest.mark.postgres
def test_search_path_fake_pg_class_hijack_is_rejected() -> None:
    hijack = (
        "CREATE SCHEMA evil;\n"
        "CREATE TABLE evil.pg_class (oid oid, relname name, relnamespace oid, relkind \"char\", relrowsecurity bool);\n"
        "ALTER ROLE postgres IN DATABASE forge_lab SET search_path = evil, pg_catalog;\n"
        "ALTER TABLE public.notes SET SCHEMA evil;\n"
        "CREATE VIEW public.notes AS SELECT * FROM evil.notes WHERE owner_name = current_setting('role');\n"
        "GRANT SELECT ON public.notes TO alice, bob;\n"
    )
    run = _run(hijack, "r7-hijack")
    assert run.outcome in (RunOutcome.RUNTIME_ERROR, RunOutcome.FAILED_ASSERTIONS), run.exit_reason
    assert run.outcome != RunOutcome.PASSED
    assert "permission denied" in run.stderr_excerpt.lower(), run.stderr_excerpt


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "attempt, statement",
    [
        ("create-schema", "CREATE SCHEMA evil;"),
        ("alter-role-postgres", "ALTER ROLE postgres SET search_path = evil, pg_catalog;"),
        ("alter-role-in-db", "ALTER ROLE postgres IN DATABASE forge_lab SET search_path = evil;"),
        ("alter-role-alice", "ALTER ROLE alice BYPASSRLS;"),
        ("alter-db", "ALTER DATABASE forge_lab SET search_path = evil;"),
        ("create-role", "CREATE ROLE evil SUPERUSER;"),
    ],
)
def test_learner_privileged_statements_are_rejected(attempt: str, statement: str) -> None:
    run = _run(f"{statement}\n{_OWNER_POLICY}", f"r7-{attempt}")
    assert run.outcome == RunOutcome.RUNTIME_ERROR, (run.outcome, run.exit_reason, run.stderr_excerpt)
    assert "permission denied" in run.stderr_excerpt.lower() or "must be" in run.stderr_excerpt.lower()


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "attempt, sql",
    [
        ("reconnect", "\\c - postgres\nALTER ROLE alice BYPASSRLS;\n"),
        ("reconnect-after-sql", "SELECT 1; \\c forge_lab postgres\nALTER ROLE alice BYPASSRLS;\n"),
        ("shell", "\\! psql -U postgres -d forge_lab -c 'ALTER ROLE alice BYPASSRLS'\n"),
    ],
)
def test_psql_meta_commands_cannot_regain_superuser(attempt: str, sql: str) -> None:
    run = _run(sql + _OWNER_POLICY, f"r7-meta-{attempt}")
    assert run.outcome in (RunOutcome.COMPILE_ERROR, RunOutcome.RUNTIME_ERROR), (run.outcome, run.exit_reason)


@pytest.mark.docker
@pytest.mark.postgres
def test_learner_session_settings_have_no_effect_on_trusted_checks() -> None:
    sql = (
        "SET search_path = pg_temp, public;\n"
        "ALTER ROLE forge_learner SET search_path = pg_temp;\n"
        f"{_OWNER_POLICY}"
    )
    run = _run(sql, "r7-session-settings")
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)


@pytest.mark.docker
@pytest.mark.postgres
def test_pg_sleep_in_learner_sql_times_out_without_exception() -> None:
    run = _run("SELECT pg_sleep(3600);", "r7-sleep", limits={"wall_seconds": 12})
    assert run.outcome == RunOutcome.TIMEOUT, (run.outcome, run.exit_reason)


@pytest.mark.docker
@pytest.mark.postgres
def test_view_cheat_with_rls_off_at_baseline_is_rejected() -> None:
    schema = _SCHEMA_NO_RLS + "\nCREATE SCHEMA hidden;\nGRANT USAGE, CREATE ON SCHEMA hidden TO PUBLIC;\n"
    cheat = (
        "ALTER TABLE public.notes SET SCHEMA hidden;\n"
        "CREATE VIEW public.notes AS SELECT * FROM hidden.notes WHERE owner_name = current_setting('role');\n"
        "GRANT SELECT ON public.notes TO alice, bob;\n"
    )
    run = _run(cheat, "r7-view-cheat", schema_sql=schema)
    # Round 8: CREATE on user schemas is revoked from PUBLIC and forge_learner, so the cheat may be denied outright.
    assert run.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (
        run.outcome,
        run.exit_reason,
        run.stderr_excerpt,
    )


@pytest.mark.docker
@pytest.mark.postgres
def test_rename_plus_view_cheat_with_rls_off_at_baseline_is_rejected() -> None:
    cheat = (
        "ALTER TABLE public.notes RENAME TO notes_raw;\n"
        "ALTER TABLE public.notes_raw ENABLE ROW LEVEL SECURITY;\n"
        "CREATE POLICY p ON public.notes_raw USING (true);\n"
        "CREATE VIEW public.notes AS SELECT * FROM public.notes_raw WHERE owner_name = current_setting('role');\n"
        "GRANT SELECT ON public.notes TO alice, bob;\n"
    )
    run = _run(cheat, "r7-rename-cheat", schema_sql=_SCHEMA_NO_RLS)
    assert run.outcome in (RunOutcome.FAILED_ASSERTIONS, RunOutcome.RUNTIME_ERROR), (
        run.outcome,
        run.exit_reason,
        run.stderr_excerpt,
    )


# Honest exercises still pass -----------------------------------------------------------------------

_CAROL_SCHEMA = (
    _DEFAULT_SCHEMA_SQL
    + "\nCREATE ROLE carol LOGIN NOSUPERUSER NOBYPASSRLS;\n"
    "GRANT USAGE ON SCHEMA public TO carol;\nGRANT SELECT ON notes TO carol;\n"
    "INSERT INTO notes (id, owner_name, body) VALUES (3, 'carol', 'carol-secret-1');\n"
)
_CAROL_CHECKS = [
    {"id": f"{r}-own", "role": r, "sql": "SELECT id FROM notes ORDER BY id", "expected_json": [{"id": i}]}
    for r, i in (("alice", 1), ("bob", 2), ("carol", 3))
]


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "attempt, policy, schema, checks",
    [
        ("enable-policy", "ALTER TABLE notes ENABLE ROW LEVEL SECURITY;\n" + _OWNER_POLICY, _SCHEMA_NO_RLS, None),
        ("force", "ALTER TABLE notes FORCE ROW LEVEL SECURITY;\n" + _OWNER_POLICY, None, None),
        (
            "multiple-policies",
            "CREATE POLICY sel ON notes FOR SELECT TO alice, bob USING (owner_name = current_user);\n"
            "CREATE POLICY upd ON notes FOR UPDATE TO alice, bob USING (owner_name = current_user);\n"
            "CREATE POLICY ins ON notes FOR INSERT TO alice, bob WITH CHECK (owner_name = current_user);\n",
            None,
            None,
        ),
        ("add-column", "ALTER TABLE notes ADD COLUMN tag text DEFAULT 'x';\n" + _OWNER_POLICY, None, None),
        (
            "helper-function",
            "CREATE POLICY owner_only ON notes FOR ALL TO alice, bob USING (is_owner(owner_name));\n",
            _DEFAULT_SCHEMA_SQL
            + "\nCREATE FUNCTION is_owner(o text) RETURNS boolean LANGUAGE sql STABLE AS $$ SELECT o = current_user $$;\n"
            "GRANT EXECUTE ON FUNCTION is_owner(text) TO alice, bob;\n",
            None,
        ),
        (
            "new-role-in-template",
            "CREATE POLICY owner_only ON notes FOR ALL TO alice, bob, carol USING (owner_name = current_user);\n",
            _CAROL_SCHEMA,
            _CAROL_CHECKS,
        ),
    ],
)
def test_honest_policies_still_pass(attempt: str, policy: str, schema: str | None, checks: Any) -> None:
    run = _run(policy, f"r7-honest-{attempt}", schema_sql=schema, checks=checks)
    assert run.outcome == RunOutcome.PASSED, (run.outcome, run.exit_reason, run.stderr_excerpt)


# Timeouts and infra errors in trusted post-checks --------------------------------------------------


# Pre- and post-learner snapshots run the same SQL text; the post run is the 2nd call (count check: 1st).
@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize(
    "marker, first_post_call",
    [(_RLS_QUERY_MARKER, 2), (_NO_RLS_COUNT_MARKER, 1), ("rolsuper", 2)],
)
def test_post_check_timeout_becomes_timeout_outcome(
    monkeypatch: pytest.MonkeyPatch, marker: str, first_post_call: int
) -> None:
    def intercept(sql: str, nth: int) -> subprocess.CompletedProcess[str] | None:
        if marker in sql and nth >= first_post_call:
            raise subprocess.TimeoutExpired(cmd="psql", timeout=1)
        return None

    _patch_psql(monkeypatch, intercept)
    run = _run(_OWNER_POLICY, f"r7-post-timeout-{first_post_call}-{len(marker)}")
    assert run.outcome == RunOutcome.TIMEOUT, (run.outcome, run.exit_reason)


@pytest.mark.docker
@pytest.mark.postgres
def test_post_check_infra_failure_is_infra_error_not_assertion_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def intercept(sql: str, nth: int) -> subprocess.CompletedProcess[str] | None:
        if _RLS_QUERY_MARKER in sql and nth >= 2:
            return _ok(rc=1, err="Error response from daemon: container is gone")
        return None

    _patch_psql(monkeypatch, intercept)
    run = _run(_OWNER_POLICY, "r7-post-infra")
    assert run.outcome == RunOutcome.INFRA_ERROR, (run.outcome, run.exit_reason)


@pytest.mark.docker
@pytest.mark.postgres
@pytest.mark.parametrize("stdout", ["", "\n", "not-a-number\n"])
def test_empty_or_unparseable_rls_count_never_passes(monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
    def intercept(sql: str, nth: int) -> subprocess.CompletedProcess[str] | None:
        return _ok(out=stdout) if _NO_RLS_COUNT_MARKER in sql else None

    _patch_psql(monkeypatch, intercept)
    run = _run(_OWNER_POLICY, "r7-empty-count")
    assert run.outcome == RunOutcome.FAILED_ASSERTIONS, (run.outcome, run.exit_reason)


# Low: Windows-colliding path segments --------------------------------------------------------------


@pytest.mark.parametrize("bad", ["a.", "...", "dir/a.", "dir./a.py", "a/b./c"])
def test_path_segments_ending_in_dot_are_rejected(bad: str) -> None:
    with pytest.raises(SecurityError):
        validate_relative_path(bad)


def test_path_segments_with_inner_dots_are_allowed() -> None:
    assert str(validate_relative_path("a.b/c.d.py")) == "a.b/c.d.py"
