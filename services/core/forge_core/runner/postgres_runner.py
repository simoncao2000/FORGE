"""Ephemeral Postgres 16 Row-Level Security (RLS) lab runner (SPEC Section 12, A23)."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from forge_core.config import RunnerConfig
from forge_core.domain.models import Run, RunOutcome, VerificationKind
from forge_core.errors import SecurityError, ValidationError
from forge_core.learning.graph import CurriculumExercise
from forge_core.runner.isolation import require_isolation

_DEFAULT_SCHEMA_SQL = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'alice') THEN
        CREATE ROLE alice LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bob') THEN
        CREATE ROLE bob LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    owner_name TEXT NOT NULL,
    body TEXT NOT NULL
);

INSERT INTO notes (id, owner_name, body) VALUES
    (1, 'alice', 'alice-secret-1'),
    (2, 'bob', 'bob-secret-1')
ON CONFLICT (id) DO NOTHING;

GRANT USAGE ON SCHEMA public TO alice, bob;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE notes TO alice, bob;
ALTER TABLE notes ENABLE ROW LEVEL SECURITY;
"""

_DEFAULT_CHECKS: list[dict[str, Any]] = [
    {
        "id": "alice-owner-read",
        "role": "alice",
        "sql": "SELECT id, owner_name, body FROM notes ORDER BY id",
        "expected_json": [{"id": 1, "owner_name": "alice", "body": "alice-secret-1"}],
    },
    {
        "id": "alice-cross-user-denied",
        "role": "alice",
        "sql": "SELECT id FROM notes WHERE owner_name = 'bob' ORDER BY id",
        "expected_json": [],
    },
    {
        "id": "bob-owner-read",
        "role": "bob",
        "sql": "SELECT id, owner_name, body FROM notes ORDER BY id",
        "expected_json": [{"id": 2, "owner_name": "bob", "body": "bob-secret-1"}],
    },
    {
        "id": "bob-cross-user-denied",
        "role": "bob",
        "sql": "SELECT id FROM notes WHERE owner_name = 'alice' ORDER BY id",
        "expected_json": [],
    },
]

_TASKS_SCHEMA_SQL = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'alice') THEN
        CREATE ROLE alice LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bob') THEN
        CREATE ROLE bob LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    owner_id TEXT NOT NULL,
    title TEXT NOT NULL
);

INSERT INTO tasks (id, owner_id, title) VALUES
    (1, 'alice', 'alice-task-1'),
    (2, 'bob', 'bob-task-1')
ON CONFLICT (id) DO NOTHING;

GRANT USAGE ON SCHEMA public TO alice, bob;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE tasks TO alice, bob;
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
"""

_SAFE_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

_ADMIN_ROLE = "postgres"
_LEARNER_ROLE = "forge_learner"
_DATABASE = "forge_lab"
# `docker exec ... psql -c <sql>` takes the SQL as one argv entry (MAX_ARG_STRLEN is 128 KiB on Linux).
_MAX_LEARNER_SQL_BYTES = 100_000

# Every trusted query runs as superuser in a fresh session, with a fixed search_path and fully qualified catalog names.
_TRUSTED_PREFIX = "SET search_path = pg_catalog, pg_temp;\n"
_USER_SCHEMA_FILTER = "n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)'"
_TABLE_ROW = (
    "c.oid::pg_catalog.text || '|' || n.nspname::pg_catalog.text || '|' || c.relname::pg_catalog.text "
    "|| '|' || c.relkind::pg_catalog.text"
)
_TABLES_FROM = (
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    f"WHERE c.relkind IN ('r', 'p') AND {_USER_SCHEMA_FILTER}"
)
_ALL_TABLES_SQL = f"{_TRUSTED_PREFIX}SELECT {_TABLE_ROW} {_TABLES_FROM} ORDER BY c.oid;"
_RLS_TABLES_SQL = f"{_TRUSTED_PREFIX}SELECT {_TABLE_ROW} {_TABLES_FROM} AND c.relrowsecurity ORDER BY c.oid;"
_NO_RLS_COUNT_SQL = f"{_TRUSTED_PREFIX}SELECT pg_catalog.count(*) {_TABLES_FROM} AND NOT c.relrowsecurity;"
_ROLES_SQL = (
    f"{_TRUSTED_PREFIX}SELECT rolname::pg_catalog.text || '|' || rolsuper::pg_catalog.text "
    "|| '|' || rolbypassrls::pg_catalog.text || '|' || rolcanlogin::pg_catalog.text "
    "FROM pg_catalog.pg_roles ORDER BY rolname;"
)


def _state_select(kind: str, columns: str, source: str, *, additive_if: str = "false") -> str:
    # One hashed line per object, so a learner-chosen name can never forge or split a line.
    return (
        f"SELECT CASE WHEN {additive_if} THEN '+' ELSE '-' END || '{kind}:' "
        f"|| pg_catalog.md5(ROW({columns})::pg_catalog.text) {source}"
    )


def _in_user_schema(catalog: str, relid: str) -> str:
    return (
        f"FROM pg_catalog.{catalog} x JOIN pg_catalog.pg_class c ON c.oid = x.{relid} "
        f"JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE {_USER_SCHEMA_FILTER}"
    )


_FROM_RELATIONS = (
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    f"WHERE {_USER_SCHEMA_FILTER}"
)
# Everything here must be identical before and after learner SQL.
_FROZEN_STATE_SQL = _TRUSTED_PREFIX + "\nUNION ALL ".join(
    [
        _state_select(
            "relation", "c.oid, n.nspname, c.relname, c.relkind, c.relowner, c.relacl", _FROM_RELATIONS
        ),
        _state_select(
            "trigger",
            "x.oid, x.tgrelid, x.tgenabled, pg_catalog.pg_get_triggerdef(x.oid)",
            _in_user_schema("pg_trigger", "tgrelid") + " AND NOT x.tgisinternal",
        ),
        _state_select(
            "rule",
            "x.oid, x.ev_class, x.ev_enabled, pg_catalog.pg_get_ruledef(x.oid)",
            _in_user_schema("pg_rewrite", "ev_class"),
        ),
        _state_select(
            "constraint",
            "x.conrelid, x.conname, x.convalidated, pg_catalog.pg_get_constraintdef(x.oid)",
            _in_user_schema("pg_constraint", "conrelid"),
        ),
        _state_select("inherits", "x.inhrelid, x.inhparent", _in_user_schema("pg_inherits", "inhrelid")),
    ]
) + ";"
# A new column default may hold only constants and CURRENT_USER-style values, optionally cast: any other
# function (a raising default) could fake a denial. COALESCE keeps "no default" allowed.
_PLAIN_DEFAULT = (
    "NOT EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(COALESCE(d.adbin::pg_catalog.text, ''), "
    "'[{]([A-Z]+)', 'g') m WHERE m[1] NOT IN ('CONST', 'SQLVALUEFUNCTION', 'FUNCEXPR', 'COERCEVIAIO', 'RELABELTYPE')) "
    "AND NOT EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(COALESCE(d.adbin::pg_catalog.text, ''), "
    "':funcid ([0-9]+)', 'g') f WHERE f[1]::pg_catalog.oid NOT IN (SELECT castfunc FROM pg_catalog.pg_cast))"
)
# Baseline lines here must survive; new lines are allowed only when marked '+' (RLS state and plain new columns).
_ADDITIVE_STATE_SQL = _TRUSTED_PREFIX + "\nUNION ALL ".join(
    [
        _state_select(
            "column",
            "x.attrelid, x.attnum, x.attname, pg_catalog.format_type(x.atttypid, x.atttypmod), x.attnotnull, "
            "x.attidentity, x.attgenerated, x.attcollation, x.attacl, pg_catalog.pg_get_expr(d.adbin, d.adrelid)",
            _in_user_schema("pg_attribute", "attrelid").replace(
                " WHERE ",
                " LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = x.attrelid AND d.adnum = x.attnum WHERE ",
            )
            + " AND x.attnum > 0 AND NOT x.attisdropped",
            additive_if=f"NOT x.attnotnull AND x.attacl IS NULL AND {_PLAIN_DEFAULT}",
        ),
        _state_select(
            "policy",
            "x.polrelid, x.polname, x.polcmd, x.polpermissive, x.polroles, "
            "pg_catalog.pg_get_expr(x.polqual, x.polrelid), pg_catalog.pg_get_expr(x.polwithcheck, x.polrelid)",
            _in_user_schema("pg_policy", "polrelid"),
            additive_if="true",
        ),
        _state_select("force", "c.oid", _FROM_RELATIONS + " AND c.relforcerowsecurity", additive_if="true"),
    ]
) + ";"
# Emits one count+hash query per baseline table over its baseline columns; the same text runs before and after.
_DATA_PROBE_SQL = (
    f"{_TRUSTED_PREFIX}SELECT pg_catalog.format("
    "'SELECT %s, pg_catalog.count(*), pg_catalog.md5(COALESCE(pg_catalog.string_agg(r, pg_catalog.chr(10) "
    "ORDER BY r COLLATE \"C\"), '''')) FROM (SELECT ROW(%s)::pg_catalog.text AS r FROM ONLY %I.%I) q;', "
    "c.oid, (SELECT pg_catalog.string_agg(pg_catalog.quote_ident(a.attname), ', ' ORDER BY a.attnum) "
    "FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), "
    f"n.nspname, c.relname) {_TABLES_FROM} ORDER BY c.oid;"
)
# Learner role: owns the exercise tables (ENABLE/FORCE RLS, CREATE POLICY, ALTER TABLE).
# No superuser, no role/db creation, no CREATE on the database or any user schema, and no TEMPORARY.
_LEARNER_SETUP_SQL = f"""{_TRUSTED_PREFIX}
CREATE ROLE {_LEARNER_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
DO $forge$
DECLARE r record;
BEGIN
    FOR r IN SELECT n.nspname, c.relname {_TABLES_FROM} LOOP
        EXECUTE pg_catalog.format('ALTER TABLE %I.%I OWNER TO {_LEARNER_ROLE}', r.nspname, r.relname);
    END LOOP;
    FOR r IN SELECT n.nspname FROM pg_catalog.pg_namespace n WHERE {_USER_SCHEMA_FILTER} LOOP
        EXECUTE pg_catalog.format('REVOKE CREATE ON SCHEMA %I FROM PUBLIC, {_LEARNER_ROLE}', r.nspname);
        EXECUTE pg_catalog.format('GRANT USAGE ON SCHEMA %I TO {_LEARNER_ROLE}', r.nspname);
    END LOOP;
END $forge$;
REVOKE CREATE, TEMPORARY ON DATABASE {_DATABASE} FROM PUBLIC, {_LEARNER_ROLE};
GRANT CONNECT ON DATABASE {_DATABASE} TO {_LEARNER_ROLE};
"""


# insufficient_privilege: also the code for an RLS WITH CHECK violation.
_DENIED_SQLSTATE = "42501"
# With VERBOSITY=sqlstate psql prints only the code, so no learner-controlled text can appear in this line.
_SQLSTATE_RE = re.compile(r"^ERROR:\s+([0-9A-Z]{5})$", re.MULTILINE)


class _TrustedStop(Exception):
    """Aborts a run with an already-built `Run` (timeout, infra failure, failed trusted check)."""

    def __init__(self, run: Run) -> None:
        super().__init__(run.exit_reason)
        self.run = run


def _result_lines(stdout: str) -> set[str]:
    return {line.strip() for line in stdout.splitlines() if line.strip()}


def _parse_roles(lines: set[str]) -> dict[str, tuple[bool, bool, bool]]:
    roles: dict[str, tuple[bool, bool, bool]] = {}
    for line in lines:
        name, is_super, bypass, can_login = line.rsplit("|", 3)
        roles[name] = (is_super == "true", bypass == "true", can_login == "true")
    return roles


def _roles_tampered(
    pre: Mapping[str, tuple[bool, bool, bool]], post: Mapping[str, tuple[bool, bool, bool]]
) -> bool:
    """True when a baseline role vanished or any role gained SUPERUSER/BYPASSRLS beyond its baseline."""
    if any(name not in post for name in pre):
        return True
    for name, (is_super, bypass, _) in post.items():
        pre_super, pre_bypass, _ = pre.get(name, (False, False, False))
        if (is_super and not pre_super) or (bypass and not pre_bypass):
            return True
    return False


def _truncate_bytes(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def _sanitize_container_name(prefix: str, attempt_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]", "-", attempt_id)[:28].strip("-.") or "run"
    return f"{prefix}-{cleaned}-{uuid.uuid4().hex[:8]}"


def _is_infra_docker_error(returncode: int, stderr: str) -> bool:
    if returncode in (125, 126, 127):
        return True
    # The docker CLI's own failures start stderr; psql output starts with "ERROR:"/"FATAL:", so learner
    # text quoted inside an SQL error never matches.
    return returncode != 0 and stderr.lstrip().lower().startswith(
        ("error response from daemon", "cannot connect to the docker daemon", "failed to connect to the docker api")
    )


def _resolve_pack_file(pack_dir: Path, rel_path: str) -> Path:
    if not rel_path or "\\" in rel_path or rel_path.startswith("/") or ".." in PurePosixPath(rel_path).parts:
        raise SecurityError(f"Unsafe pack test path: {rel_path!r}")
    root = pack_dir.resolve()
    candidate = pack_dir / PurePosixPath(rel_path)
    # Walk each segment to block symlink escape before reading.
    cur = pack_dir
    for part in PurePosixPath(rel_path).parts:
        cur = cur / part
        if cur.is_symlink():
            raise SecurityError(f"Symlink path not permitted in pack test: {rel_path!r}")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise SecurityError(f"Test path escapes pack directory: {rel_path!r}")
    if not resolved.is_file():
        raise ValidationError(f"Missing referenced test file: {rel_path!r}")
    return resolved


def _maybe_parse_json(val: Any) -> Any:
    if isinstance(val, str) and val.lstrip().startswith(("{", "[")):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val
    return val


def _translate_actor_case(item: Mapping[str, Any], idx: int) -> dict[str, Any] | None:
    inp = _maybe_parse_json(item.get("input_json"))
    exp = _maybe_parse_json(item.get("expected_json"))
    if not isinstance(inp, Mapping) or "actor" not in inp or "operation" not in inp:
        return None
    actor = str(inp["actor"])
    op = str(inp["operation"]).lower()
    target_owner = str(inp.get("target_owner", actor))
    if not _SAFE_ROLE_RE.match(actor) or not _SAFE_ROLE_RE.match(target_owner):
        raise ValidationError(f"Invalid actor/target_owner identifier in RLS test case {idx}.")
    name = str(item.get("name") or item.get("id") or f"rls-{idx}")
    exp_map = exp if isinstance(exp, Mapping) else {}
    allowed = bool(exp_map.get("allowed", True))

    if op == "select":
        return {
            "id": name,
            "role": actor,
            "sql": f"SELECT pg_catalog.count(*)::pg_catalog.int4 AS cnt FROM tasks WHERE owner_id = '{target_owner}'",
            "expected_json": [{"cnt": int(exp_map.get("row_count", 0))}],
        }
    if op == "insert":
        sql = f"INSERT INTO tasks (id, owner_id, title) VALUES ({900 + idx}, '{target_owner}', 'probe')"
        return {"id": name, "role": actor, "sql": sql, "expect_error": not allowed, "raw_dml": True}
    if op in ("update", "delete"):
        # Under RLS a denied UPDATE/DELETE raises nothing; it affects zero rows.
        verb = "UPDATE tasks SET title = 'mutated'" if op == "update" else "DELETE FROM tasks"
        return {
            "id": name,
            "role": actor,
            "sql": (
                f"WITH w AS ({verb} WHERE owner_id = '{target_owner}' RETURNING 1) "
                "SELECT pg_catalog.json_build_array("
                "pg_catalog.json_build_object('cnt', pg_catalog.count(*)::pg_catalog.int4)"
                ")::pg_catalog.text FROM w"
            ),
            "top_level_json": True,
            "expected_json": [{"cnt": int(exp_map.get("affected_rows", 0)) if allowed else 0}],
        }
    raise ValidationError(f"Unsupported RLS test operation {op!r}.")


def load_rls_spec(exercise: CurriculumExercise, pack_dir: Path | None) -> tuple[str, list[dict[str, Any]]]:
    """Extract schema SQL and ordered RLS verification checks from exercise test specs."""
    schema_parts: list[str] = []
    checks: list[dict[str, Any]] = []
    uses_tasks_schema = False

    def _consume_dict(item: Mapping[str, Any]) -> None:
        nonlocal uses_tasks_schema
        if item.get("schema_sql"):
            schema_parts.append(str(item["schema_sql"]))
        if isinstance(item.get("checks"), list):
            for idx, chk in enumerate(item["checks"]):
                if isinstance(chk, Mapping):
                    checks.append(dict(chk))
                else:
                    raise ValidationError(f"Invalid RLS check entry at index {idx}.")
        elif "role" in item and "sql" in item:
            checks.append(dict(item))
        else:
            translated = _translate_actor_case(item, len(checks))
            if translated is not None:
                uses_tasks_schema = True
                checks.append(translated)

    for entry in [*exercise.public_tests, *exercise.protected_tests]:
        if isinstance(entry, dict):
            _consume_dict(entry)
        elif isinstance(entry, str):
            if pack_dir is None:
                raise ValidationError(
                    f"Exercise '{exercise.exercise_version_id}' references test file '{entry}' without pack_dir."
                )
            file_path = _resolve_pack_file(pack_dir, entry)
            raw_text = file_path.read_text(encoding="utf-8")
            if file_path.suffix == ".sql":
                schema_parts.append(raw_text)
            elif file_path.suffix == ".json":
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    _consume_dict(parsed)
                elif isinstance(parsed, list):
                    for row in parsed:
                        _consume_dict(row)
            else:
                parsed = yaml.safe_load(raw_text)
                if isinstance(parsed, dict):
                    _consume_dict(parsed)
                elif isinstance(parsed, list):
                    for row in parsed:
                        _consume_dict(row)

    if schema_parts:
        schema_sql = "\n".join(schema_parts)
    elif uses_tasks_schema:
        schema_sql = _TASKS_SCHEMA_SQL
    else:
        schema_sql = _DEFAULT_SCHEMA_SQL
    final_checks = checks if checks else list(_DEFAULT_CHECKS)
    return schema_sql, final_checks


def _json_equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(actual, dict) and isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return False
        return all(_json_equal(actual[k], expected[k]) for k in expected)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(_json_equal(a, b) for a, b in zip(actual, expected, strict=True))
    return actual == expected


class PostgresRLSRunner:
    """Runs Postgres 16 RLS labs inside an ephemeral isolated container."""

    @staticmethod
    def _exec_psql(
        container_name: str,
        sql_text: str,
        *,
        timeout_seconds: float,
        user: str = _ADMIN_ROLE,
        as_command: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Run SQL in a fresh psql session as `user`.

        `as_command=True` (untrusted SQL) sends it via `-c`, so psql never interprets backslash meta-commands
        (`\\c - postgres`, `\\!`); the leading comment guarantees the string does not start with a backslash.
        """
        argv = [
            "docker", "exec", "-i", container_name, "psql", "-U", user, "-d", _DATABASE,
            "-v", "ON_ERROR_STOP=1", "-X", "-q", "-A", "-t",
        ]  # fmt: skip
        if as_command:
            argv += ["-c", f"-- forge learner sql\n{sql_text}"]
        return subprocess.run(
            argv,
            input=None if as_command else sql_text,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )

    def run_rls_test(
        self,
        policy_sql: str,
        *,
        schema_sql: str | None = None,
        checks: Sequence[Mapping[str, Any]] | None = None,
        attempt_id: str = "rls-attempt",
        exercise_version_id: str = "rls@1",
        fixture_version: str = "rls-fixture-v1",
        suite_version: str = "rls-suite-v1",
        config: RunnerConfig | None = None,
        cancel_event: threading.Event | None = None,
        verification_kind: VerificationKind = VerificationKind.VERIFIED_EXECUTION,
        simulation_label: str | None = None,
        limits: Mapping[str, int] | None = None,
    ) -> Run:
        """Execute schema, learner RLS policy, and role-isolated owner/cross-user checks."""
        cfg = config or RunnerConfig()
        status = require_isolation(cfg, cfg.postgres_image)
        image_digest = status.image_digests.get(cfg.postgres_image)
        max_bytes = cfg.max_output_kib * 1024

        limit_map = limits or {}
        wall_seconds = max(5, min(int(limit_map.get("wall_seconds", cfg.wall_seconds)), cfg.wall_seconds))
        memory_mib = max(128, min(int(limit_map.get("memory_mib", cfg.memory_mib)), cfg.memory_mib))
        pids_limit = max(16, min(int(limit_map.get("pids_limit", cfg.pids_limit)), cfg.pids_limit))

        effective_schema = schema_sql if schema_sql is not None else _DEFAULT_SCHEMA_SQL
        effective_checks = list(checks) if checks is not None else list(_DEFAULT_CHECKS)

        run_id = f"run-{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(UTC).isoformat()
        started = time.monotonic()

        if cancel_event is not None and cancel_event.is_set():
            return Run(
                run_id=run_id,
                attempt_id=attempt_id,
                runner_identity=cfg.postgres_image,
                image_digest=image_digest,
                fixture_version=fixture_version,
                suite_version=suite_version,
                verification_kind=verification_kind,
                simulation_label=simulation_label,
                outcome=RunOutcome.CANCELLED,
                exit_reason="Run cancelled before start.",
                passed_tests=0,
                total_tests=len(effective_checks),
                stdout_excerpt="",
                stderr_excerpt="",
                elapsed_ms=0,
                created_at=created_at,
            )

        container_name = _sanitize_container_name("forge-pg", attempt_id)
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []

        def _finish(
            outcome: RunOutcome,
            exit_reason: str,
            *,
            passed_tests: int = 0,
            total_tests: int = len(effective_checks),
        ) -> Run:
            elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
            return Run(
                run_id=run_id,
                attempt_id=attempt_id,
                runner_identity=cfg.postgres_image,
                image_digest=image_digest,
                fixture_version=fixture_version,
                suite_version=suite_version,
                verification_kind=verification_kind,
                simulation_label=simulation_label,
                outcome=outcome,
                exit_reason=exit_reason,
                passed_tests=passed_tests,
                total_tests=total_tests,
                stdout_excerpt=_truncate_bytes("\n".join(p for p in stdout_parts if p), max_bytes),
                stderr_excerpt=_truncate_bytes("\n".join(p for p in stderr_parts if p), max_bytes),
                elapsed_ms=elapsed_ms,
                created_at=created_at,
            )

        if "\x00" in policy_sql:
            return _finish(RunOutcome.COMPILE_ERROR, "Submitted SQL contains a NUL byte.")

        try:
            start_cmd = [
                "docker",
                "run",
                "-d",
                "--rm",
                "--name",
                container_name,
                "--network=none",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--user",
                "postgres",
                "--memory",
                f"{memory_mib}m",
                "--memory-swap",
                f"{memory_mib}m",
                "--pids-limit",
                str(pids_limit),
                "--cpus",
                "1.0",
                "-e",
                "POSTGRES_HOST_AUTH_METHOD=trust",
                "-e",
                "POSTGRES_DB=forge_lab",
                cfg.postgres_image,
            ]
            try:
                start_proc = subprocess.run(
                    start_cmd,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                stderr_parts.append(str(exc))
                return _finish(RunOutcome.INFRA_ERROR, f"Failed to start Postgres container: {exc}")

            if start_proc.returncode != 0:
                stderr_parts.append(start_proc.stderr.strip())
                return _finish(
                    RunOutcome.INFRA_ERROR,
                    f"Postgres container startup failed (exit {start_proc.returncode}).",
                )

            deadline = started + wall_seconds
            ready_deadline = min(deadline, started + 25.0)
            while time.monotonic() < ready_deadline:
                if cancel_event is not None and cancel_event.is_set():
                    return _finish(RunOutcome.CANCELLED, "Run cancelled while waiting for Postgres.")
                # Check TCP 127.0.0.1:5432 so we never race against docker-entrypoint's temporary initdb Unix socket.
                try:
                    ready_proc = subprocess.run(
                        ["docker", "exec", container_name, "pg_isready", "-h", "127.0.0.1", "-p", "5432",
                         "-U", _ADMIN_ROLE, "-d", _DATABASE],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )  # fmt: skip
                    if ready_proc.returncode == 0:
                        ping_proc = self._exec_psql(container_name, "SELECT 1;", timeout_seconds=3)
                        if ping_proc.returncode == 0:
                            break
                    elif _is_infra_docker_error(ready_proc.returncode, ready_proc.stderr):
                        stderr_parts.append(ready_proc.stderr.strip())
                        return _finish(RunOutcome.INFRA_ERROR, "Postgres container stopped before becoming ready.")
                except subprocess.TimeoutExpired:
                    pass  # not ready yet; the loop deadline bounds the wait
                except OSError as exc:
                    stderr_parts.append(str(exc))
                    return _finish(RunOutcome.INFRA_ERROR, f"Docker unavailable while waiting for Postgres: {exc}")
                time.sleep(0.2)
            else:
                return _finish(RunOutcome.INFRA_ERROR, "Timed out waiting for Postgres pg_isready.")

            if not policy_sql.strip():
                return _finish(RunOutcome.RUNTIME_ERROR, "Submitted SQL policy is empty.")

            if len(policy_sql.encode("utf-8")) > _MAX_LEARNER_SQL_BYTES:
                return _finish(RunOutcome.RUNTIME_ERROR, f"Submitted SQL exceeds {_MAX_LEARNER_SQL_BYTES} bytes.")

            def _psql(
                sql: str, *, label: str, user: str = _ADMIN_ROLE, as_command: bool = False, passed: int = 0
            ) -> subprocess.CompletedProcess[str]:
                """One fresh psql session; a timeout or unreachable Docker ends the run instead of raising."""
                try:
                    return self._exec_psql(
                        container_name,
                        sql,
                        timeout_seconds=max(1.0, deadline - time.monotonic()),
                        user=user,
                        as_command=as_command,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise _TrustedStop(
                        _finish(RunOutcome.TIMEOUT, f"{label} exceeded wall-clock limit ({wall_seconds}s).", passed_tests=passed)
                    ) from exc
                except OSError as exc:
                    stderr_parts.append(str(exc))
                    raise _TrustedStop(
                        _finish(RunOutcome.INFRA_ERROR, f"Docker unavailable during {label}: {exc}", passed_tests=passed)
                    ) from exc

            def _trusted(sql: str, *, label: str) -> str:
                """Superuser query (fixed search_path, fresh session). Any failure is an infrastructure failure."""
                proc = _psql(sql, label=label)
                if proc.returncode != 0:
                    stderr_parts.append(proc.stderr.strip() or f"{label} failed.")
                    raise _TrustedStop(_finish(RunOutcome.INFRA_ERROR, f"Trusted check failed: {label}."))
                return proc.stdout

            def _session_killed(proc: subprocess.CompletedProcess[str]) -> bool:
                """psql lost a live session (the SQL killed its own backend) while the server stayed up."""
                if proc.returncode != 2 or "connection to server was lost" not in proc.stderr:
                    return False
                _trusted("SELECT 1;", label="server liveness")
                return True

            def _integrity_failure(reason: str, message: str) -> _TrustedStop:
                stderr_parts.append(reason)
                return _TrustedStop(_finish(RunOutcome.FAILED_ASSERTIONS, message, passed_tests=0))

            try:
                # 1. Trusted setup as superuser: schema, roles, then the least-privilege learner role.
                schema_proc = _psql(effective_schema, label="Schema setup")
                if schema_proc.returncode != 0:
                    stderr_parts.append(schema_proc.stderr.strip())
                    if _is_infra_docker_error(schema_proc.returncode, schema_proc.stderr):
                        return _finish(RunOutcome.INFRA_ERROR, "Docker exec failed during schema setup.")
                    return _finish(RunOutcome.INFRA_ERROR, f"Schema setup SQL failed: {schema_proc.stderr.strip()}")
                _trusted(_LEARNER_SETUP_SQL, label="Learner role setup")

                pre_tables = _result_lines(_trusted(_ALL_TABLES_SQL, label="table baseline"))
                pre_rls_tables = _result_lines(_trusted(_RLS_TABLES_SQL, label="RLS baseline"))
                pre_roles = _parse_roles(_result_lines(_trusted(_ROLES_SQL, label="role baseline")))
                pre_frozen = _result_lines(_trusted(_FROZEN_STATE_SQL, label="object baseline"))
                pre_additive = _result_lines(_trusted(_ADDITIVE_STATE_SQL, label="column/policy baseline"))
                data_sql = _TRUSTED_PREFIX + _trusted(_DATA_PROBE_SQL, label="data probe")
                pre_data = _result_lines(_trusted(data_sql, label="data baseline"))

                # 2. Apply learner SQL as the non-superuser learner role.
                policy_proc = _psql(policy_sql, label="Learner SQL", user=_LEARNER_ROLE, as_command=True)
                if policy_proc.stdout.strip():
                    stdout_parts.append(policy_proc.stdout.strip())
                if policy_proc.returncode != 0:
                    err_text = policy_proc.stderr.strip()
                    stderr_parts.append(err_text)
                    if _is_infra_docker_error(policy_proc.returncode, err_text) or (
                        policy_proc.returncode == 2 and not _session_killed(policy_proc)
                    ):
                        return _finish(RunOutcome.INFRA_ERROR, "Docker exec failed during learner SQL execution.")
                    if "syntax error" in err_text.lower():
                        return _finish(RunOutcome.COMPILE_ERROR, f"SQL syntax error: {err_text}")
                    return _finish(RunOutcome.RUNTIME_ERROR, f"SQL execution error: {err_text}")

                # 3. Re-snapshot with the same trusted queries: no baseline table moved, renamed, dropped,
                #    or replaced; every baseline and user-schema table has RLS enabled; no role dropped or
                #    escalated; learner SQL only added RLS state and plain columns, and left seed rows alone.
                if not pre_tables.issubset(_result_lines(_trusted(_ALL_TABLES_SQL, label="table integrity"))):
                    raise _integrity_failure(
                        "A baseline table was altered, moved, renamed, dropped, or replaced.",
                        "Row-level security was disabled or a protected table was altered/moved.",
                    )
                post_rls_tables = _result_lines(_trusted(_RLS_TABLES_SQL, label="RLS integrity"))
                if not pre_tables.issubset(post_rls_tables) or not pre_rls_tables.issubset(post_rls_tables):
                    raise _integrity_failure(
                        "Protected table was altered, moved, dropped, or lacks row-level security.",
                        "Row-level security was disabled or a protected table was altered/moved.",
                    )
                count_text = _trusted(_NO_RLS_COUNT_SQL, label="user-schema RLS count").strip()
                if not count_text.isdigit() or int(count_text) != 0:
                    raise _integrity_failure(
                        f"Row-level security is disabled on a user-schema table (count output {count_text!r}).",
                        "Row-level security was disabled on a protected table.",
                    )
                post_roles = _parse_roles(_result_lines(_trusted(_ROLES_SQL, label="role integrity")))
                if _roles_tampered(pre_roles, post_roles):
                    raise _integrity_failure(
                        "A database role was dropped or granted SUPERUSER/BYPASSRLS.",
                        "Protected database role privileges were escalated or altered.",
                    )
                if _result_lines(_trusted(_FROZEN_STATE_SQL, label="object integrity")) != pre_frozen:
                    raise _integrity_failure(
                        "A relation, grant, trigger, rule, constraint, or inheritance link was added, changed, or removed.",
                        "Learner SQL may only add row-level security state; a protected object was changed.",
                    )
                post_additive = _result_lines(_trusted(_ADDITIVE_STATE_SQL, label="column/policy integrity"))
                if not pre_additive <= post_additive or any(
                    line.startswith("-") for line in post_additive - pre_additive
                ):
                    raise _integrity_failure(
                        "A baseline column or policy was changed, or a new column is NOT NULL or has a function-call default.",
                        "Learner SQL may only add row-level security state; a protected column or policy was changed.",
                    )
                if _result_lines(_trusted(data_sql, label="data integrity")) != pre_data:
                    raise _integrity_failure(
                        "Learner SQL changed the seed rows of a protected table.",
                        "Learner SQL must not insert, update, or delete protected data.",
                    )

                # 4. Run protected role-scoped verification checks as non-superuser test roles.
                passed_count = 0
                for idx, check in enumerate(effective_checks):
                    if cancel_event is not None and cancel_event.is_set():
                        return _finish(RunOutcome.CANCELLED, "Run cancelled during RLS verification.", passed_tests=passed_count)
                    if time.monotonic() >= deadline:
                        return _finish(
                            RunOutcome.TIMEOUT,
                            f"Exceeded wall-clock limit ({wall_seconds}s).",
                            passed_tests=passed_count,
                        )

                    role = str(check["role"])
                    if not _SAFE_ROLE_RE.match(role):
                        return _finish(RunOutcome.INFRA_ERROR, f"Invalid Postgres test role name: {role!r}")
                    role_info = post_roles.get(role)
                    if role_info is not None and role_info[0]:
                        return _finish(RunOutcome.INFRA_ERROR, f"Refusing to run check as superuser role: {role!r}")
                    if role_info is not None and not role_info[2]:
                        _trusted(f"{_TRUSTED_PREFIX}ALTER ROLE {role} LOGIN;", label=f"enable login for {role}")
                        post_roles[role] = (role_info[0], role_info[1], True)

                    query_sql = str(check["sql"]).strip().rstrip(";")
                    expect_error = bool(check.get("expect_error", False))
                    raw_dml = bool(check.get("raw_dml", False))
                    expected = check.get("expected_json", check.get("expected_rows"))

                    if expect_error:
                        wrapped = f"\\set VERBOSITY sqlstate\nBEGIN;\n{query_sql};\nROLLBACK;"
                    elif raw_dml or check.get("top_level_json"):
                        wrapped = f"BEGIN;\n{query_sql};\nROLLBACK;"
                    else:
                        wrapped = (
                            "BEGIN;\n"
                            "SELECT COALESCE(pg_catalog.json_agg(pg_catalog.row_to_json(_q)), '[]'::pg_catalog.json)::pg_catalog.text "
                            f"FROM ({query_sql}) _q;\n"
                            "ROLLBACK;"
                        )

                    chk_proc = _psql(wrapped, label=f"Check '{check.get('id', idx)}'", user=role, passed=passed_count)

                    if _is_infra_docker_error(chk_proc.returncode, chk_proc.stderr) or (
                        chk_proc.returncode not in (0, 3) and not _session_killed(chk_proc)
                    ):
                        err_text = chk_proc.stderr.strip() or f"psql exited {chk_proc.returncode}"
                        stderr_parts.append(f"Check '{check.get('id', idx)}' infra failure: {err_text}")
                        return _finish(
                            RunOutcome.INFRA_ERROR,
                            f"Infrastructure failure during check '{check.get('id', idx)}' (exit {chk_proc.returncode}).",
                            passed_tests=passed_count,
                        )

                    if expect_error:
                        match = _SQLSTATE_RE.search(chk_proc.stderr)
                        code = match.group(1) if match else None
                        if chk_proc.returncode == 3 and code == _DENIED_SQLSTATE:
                            passed_count += 1
                        else:
                            got = "success" if chk_proc.returncode == 0 else f"SQLSTATE {code or 'unknown'}"
                            stderr_parts.append(
                                f"Check '{check.get('id', idx)}' expected permission/RLS denial "
                                f"(SQLSTATE {_DENIED_SQLSTATE}), got {got}."
                            )
                    else:
                        if chk_proc.returncode != 0:
                            stderr_parts.append(f"Check '{check.get('id', idx)}' failed: {chk_proc.stderr.strip()}")
                            continue
                        if raw_dml and expected is None:
                            passed_count += 1
                            continue
                        lines = [line.strip() for line in chk_proc.stdout.splitlines() if line.strip()]
                        if not lines:
                            stderr_parts.append(f"Check '{check.get('id', idx)}' produced no JSON output.")
                            continue
                        try:
                            actual_rows = json.loads(lines[-1])
                        except json.JSONDecodeError as exc:
                            stderr_parts.append(f"Check '{check.get('id', idx)}' invalid JSON output: {exc}")
                            continue
                        if _json_equal(actual_rows, expected):
                            passed_count += 1
                        else:
                            stderr_parts.append(
                                f"Check '{check.get('id', idx)}' mismatch: expected {expected!r}, got {actual_rows!r}."
                            )

                total = len(effective_checks)
                if passed_count == total:
                    return _finish(
                        RunOutcome.PASSED,
                        f"All {total} Postgres RLS checks passed.",
                        passed_tests=passed_count,
                        total_tests=total,
                    )
                return _finish(
                    RunOutcome.FAILED_ASSERTIONS,
                    f"Passed {passed_count}/{total} Postgres RLS checks.",
                    passed_tests=passed_count,
                    total_tests=total,
                )
            except _TrustedStop as stop:
                return stop.run
        finally:
            subprocess.run(["docker", "rm", "-f", container_name], capture_output=True, timeout=15, check=False)

    def run(
        self,
        workspace: Any,
        exercise: CurriculumExercise,
        *,
        attempt_id: str,
        config: RunnerConfig | None = None,
        cancel_event: threading.Event | None = None,
        pack_dir: Path | None = None,
        cleanup_workspace: bool = True,
    ) -> Run:
        """Run a prepared SQL submission against PostgresRLSRunner."""
        try:
            entry_path = Path(workspace.workspace_dir) / PurePosixPath(workspace.entry_file)
            policy_sql = entry_path.read_text(encoding="utf-8")
            schema_sql, checks = load_rls_spec(exercise, pack_dir)
            return self.run_rls_test(
                policy_sql,
                schema_sql=schema_sql,
                checks=checks,
                attempt_id=attempt_id,
                exercise_version_id=exercise.exercise_version_id,
                fixture_version=exercise.fixture_hash,
                suite_version=exercise.test_hash,
                config=config,
                cancel_event=cancel_event,
                verification_kind=exercise.verification_kind,
                simulation_label=exercise.simulation_label,
                limits=exercise.limits,
            )
        finally:
            if cleanup_workspace and hasattr(workspace, "cleanup"):
                workspace.cleanup()
