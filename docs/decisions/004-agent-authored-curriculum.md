# ADR-004: Empty-by-Default Installs and Agent-Authored Curriculum

**Status:** Accepted
**Date:** 2026-12-06

## Context

FORGE originally shipped 8 preloaded YAML curriculum packs (`content/packs/`, 50 skills, 18 executable labs) loaded automatically on every startup via `load_curriculum`. That created two problems for an agent-first mentor:

1. New installs started cluttered with topics the learner never asked to study, and topics outside those 8 packs (Go, Kubernetes, C++, compilers, databases) had no path into FORGE.
2. External coding agents (Claude Code, Codex, Antigravity, OpenCode) already know how to break any engineering goal into skills, prerequisites, and practice exercises, whereas FORGE's job is to validate, isolate execution, and stay the single source of truth for history, mastery, evidence, and spaced repetition.

## Decision

1. **Empty by default; SQLite is the sole curriculum store.** Preloaded packs (`content/packs/`) and pack loaders (`load_curriculum`, `check_content_migration`, `_sync_curriculum`) are removed. Fresh `forge init` creates an empty learning profile (`0` skills, `0` exercises). Progress and mastery responses never invent values for zero denominators or unassessed skills (`p: null`, `display_label: "unassessed"`, `fraction: null`).
2. **Schema additions (`004_agent_authored_curriculum.sql`).**
   - `skills` gains `origin` (`agent` | `legacy_pack`, defaulting existing rows to `legacy_pack`), `author` (`agent_client`), `difficulty`, `created_at`, `updated_at`.
   - `skill_prerequisites` stores directed prerequisite edges with `CHECK (skill_id != prerequisite_id)`, foreign-key cascades, and a backfill from existing `skill_versions.prerequisite_ids`.
   - `exercise_versions` gains `origin`, `author`, `file_allowlist`, `entry_command_template`, `limits`, `starter_files`, `public_tests`, `protected_tests`, `reference_solution`, `created_at` so executable exercises live self-contained in SQLite without disk packs.
   - `learners` and `sessions` gain structured `learning_objectives` (`goal -> skill_ids`).
   - `runs` gains `test_author` (`agent_client` who authored the exercise).
3. **Agent authoring tools.** Added to `forge_core/mcp/tools.py` (served identically over `forge mcp` and `forge tool`):
   - `forge_upsert_skill` — creates a skill or bumps `skill_versions` on change without rewriting history.
   - `forge_add_prerequisite` / `forge_remove_prerequisite` — persists edges in `skill_prerequisites`, rejecting unknown skills, self-edges, and cycles.
   - `forge_create_exercise` — creates qualitative or executable exercises with inline starter files, public/hidden tests, and reference solution. Executable exercises pass `validate_exercise_quarantine` (trusted template, safe relative paths, reference solution passing in real isolated Docker, optional negative solution failing) before persistence. Tests freeze by `test_hash` at creation; modifying an exercise creates a superseding version (`@2`, `@3`), and `ForgeRepository` blocks editing any `exercise_version_id` that already has attempts.
   - `forge_set_learning_objectives` — records `{goal, skill_ids}` on the learner profile or an active session.
4. **Evidence rule for agent-authored frozen tests.** Learner code passing agent-authored, hash-frozen tests in FORGE's verified isolated runner (`--network=none`, read-only image, host-side black-box controller) is recorded as `verified_execution`. The exercise author (`agent_client`) is attached to `runs.test_author`, `grades.observed_facts`, `RunCompleted` / `GradeAccepted` events, and portfolio exports (`test_author` / `[test author: <agent>]`). Agents still cannot fabricate run results, set mastery, read hidden tests/solutions/hints outside the tracked hint path, edit tests once attempts begin, or propose assessments for executable exercises.
5. **Safe migration for existing installs (`forge content purge-preloaded`).** Defaults to `--dry-run`, reporting counts of preloaded skills, exercises, and orphaned `pack_doc` sources that would be deleted versus kept. With `--yes`, it writes an atomic backup via `backup_data`, keeps every preloaded skill/exercise referenced by learner history (attempts, grades, events, reviews, project mappings, mastery views, or agent exercises) marked `legacy_pack`, deletes untouched preloaded rows, and is idempotent across reruns.
6. **Dashboard read feeds.** Added `GET /api/v1/activity`, `GET /api/v1/sessions`, and `GET /api/v1/agent/status` (plus read-only MCP tools `forge_list_activity` and `forge_list_sessions`).

## Consequences

- Agents can teach any engineering topic from scratch while preserving FORGE's BKT, mastery policy, spaced review, and isolated execution guarantees unchanged.
- Existing learners upgrading from pre-1.2 databases keep all historical evidence intact and opt into purging unused preloaded content via `forge content purge-preloaded --yes` with an automatic backup.
- `content/fixtures/` (`ml_synthetic_events.csv`, `sample.pdf`) remains in-repo for the Section 7.5 ML Learning Lab (`A30`) and optional `pypdfium2` real-library verification (`A24`).

## Integrity amendments (post-review)

- **Mandatory negative case.** An agent-authored executable exercise is only quarantined if the unsolved starter files fail assertions, compile, or runtime. A suite the starter already passes is vacuous and is rejected at `create_exercise`, so it can never mint `verified_execution` mastery. Exercises without non-empty `starter_files` (or with starter equal to the reference) are rejected. An explicit `negative_solution` is an additional negative check, never a substitute for the starter check.
- **Submission equal to starter is rejected** at `submit_attempt` with a validation error (after the attempt-state check, before any state change; compared per file ignoring line endings and trailing whitespace), so no BKT credit can come from an unchanged starter.
- **Purge is atomic.** The keep-set is recomputed inside the `BEGIN IMMEDIATE` write transaction that deletes, after the backup, so an attempt started concurrently is never deleted. A purge that would delete nothing writes no backup. Skills referenced by `skill_prerequisites` of surviving skills, learner/session learning objectives, and session task plans are kept.
- **Migration 005** marks exercises with ids starting `agent-` as `origin='agent'` and downgrades legacy executable exercises with no inline tests or no file allowlist to manual, so missions stop recommending them and open attempts can finish.
- **Recoverable submits.** `controller.prepare` (allowlist check) runs before the attempt is locked, so a rejected submission leaves it `active`. Any unexpected runner exception moves the attempt to `evaluation_failed` (resubmittable) and workspaces are cleaned up on every path. Every file of a multi-file submission is stored (`attempts.submission_files`, migration 007) so retries re-run the full set.
- **Migration 006** moves attempts stranded in `evaluating` to `evaluation_failed` and reclassifies pre-004 `ex-transfer-%` import-diff exercises from `legacy_pack` to `agent` so purge never deletes them. New transfer exercises are always `agent` origin.
- **Downgraded legacy exercises** carry the explicit marker `quarantine_status='downgraded_legacy'` (migration 008: `origin='legacy_pack'`, `runner='manual'`, and an executable kind or non-null `starter_code`). They are excluded from scheduler, mission, and interview selection but stay resolvable for open attempts.
- **Caps.** Each hidden/public test case is limited to 64 KiB and `file_allowlist` to 32 entries.
- **Entry file is `file_allowlist[0]`.** `controller.prepare` rejects an executable workspace that lacks it, so the reference, the starter, and every submission run the same entry file. Quarantine also asserts the starter/negative run uses the reference's entry file, and always removes its temporary workspaces.

## Quarantine invariants (round 4)

Quarantine used to treat "the starter crashed" as proof that the tests discriminate. It now enforces these invariants for every agent-authored executable exercise, on every runner:

1. **Shape**, checked at `create_exercise` before any run: `file_allowlist` is non-empty; `allowlist[0]` (the entry file) is in both `starter_files` and the reference; every starter file is non-blank after `strip()`; the reference includes every starter file; starter and reference differ in at least one shared file (line endings and trailing whitespace ignored).
2. **Starter overlay.** `controller.prepare` always materializes `starter_files` overlaid with the submitted files. A submission can change or add allowlisted files but never delete a starter file. Quarantine's reference run uses the same overlay, so both sides see the same file set.
3. **The starter must fail on assertions** (`FAILED_ASSERTIONS`). `RUNTIME_ERROR` or `COMPILE_ERROR` does not count: the tests were never evaluated.
4. **A no-op probe must fail on assertions.** The entry file replaced by a runner-specific no-op (`python_blackbox`/`aws_sim`/`pdfium_*`: `def solve(_x): return None`; `ts_blackbox`: `export function solve(_x: unknown) { return null; }`; `postgres_rls`: `-- noop` + `SELECT 1;`; `rust_blackbox`: `fn main() {}`, verified on the real runner) must give `FAILED_ASSERTIONS`. The no-op runs **without** the starter overlay (only the no-op entry file exists), so a starter file cannot help it pass. This catches vacuous suites such as `expected_json: null`.
5. **`negative_solution` is an extra check** (must give `FAILED_ASSERTIONS` or `RUNTIME_ERROR`); it never replaces 3 or 4.
6. `_equals_starter` at submit time stays as a cheap early reject.

Migration 008 now marks only legacy exercises with a non-blank `starter_code` (`TRIM(COALESCE(starter_code, ''), char(9) || char(10) || char(13) || ' ') != ''`, so a lone newline counts as empty); legacy manual exercises stored `''`.

## Isolation and path invariants (rounds 5–6)

1. **Stdlib and controller isolation (function and CLI modes).** Both the Python harness and its CLI-case subprocess (`_run_cli_case`) run as `python3 -I` with `PYTHONPATH` stripped; stdlib modules load first and `/controller`, the entry directory, and `/workspace` are only *appended* to `sys.path` afterward. A learner or starter file such as `copy.py`, `json.py`, `sitecustomize.py`, or `aws_sim.py` can never auto-execute on startup or shadow a stdlib or controller module.
2. **Case-fold and prefix uniqueness.** `file_allowlist`, `starter_files`, reference and negative solutions, and submissions must not contain two file paths or directory prefixes equal under `casefold()` (e.g. `solution.py` vs `Solution.py`, or `dir/a.py` vs `Dir/b.py`), nor file-vs-directory prefix collisions (e.g. `a` vs `a/b.py` or `A` vs `a/b.py`). Enforced at `create_exercise`, in quarantine, and in `controller.prepare`, preventing host overwrites on macOS/Windows and unhandled filesystem errors.
3. **Strict filenames.** `validate_relative_path` accepts only canonical paths: `/`-joined segments matching `[A-Za-z0-9._-]+`, no `.` or `..` segment. Non-canonical forms (`./x`, `a//b`, trailing `/`, spaces, control characters, shell metacharacters) are rejected, never normalized. Paths that reach a shell script are also `shlex.quote`d (rust runner `ENTRY=`).
4. `controller.prepare` enforces `MAX_SUBMISSION_FILES` / `MAX_SUBMISSION_BYTES` on the final post-overlay file map.
5. **Postgres runner: least privilege.** `PostgresRLSRunner` runs trusted setup (default schema, roles, agent schema SQL) as superuser, then creates `forge_learner` (`NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION`), transfers ownership of every user table to it (so `ENABLE`/`FORCE ROW LEVEL SECURITY`, `CREATE POLICY` and `ADD COLUMN` work), grants `USAGE` on user schemas and `CREATE` on `public` (helper functions), and revokes `CREATE` on the database. Learner SQL is sent to a `forge_learner` session with `psql -c`, never as `postgres`, so it cannot create schemas, create or alter other roles, set role- or database-level settings, or use `\c`/`\!` to regain superuser (learner SQL over 100,000 bytes is rejected: it travels as one argv entry). Every trusted snapshot and post-check runs as superuser in a fresh session starting with `SET search_path = pg_catalog, pg_temp;` with schema-qualified catalog names, so learner-owned objects (`public.pg_class`, temp tables) cannot shadow them. The baseline snapshots `oid|schema|name|relkind` for **every** non-system table plus RLS-enabled tables and role flags; after learner SQL, post must be a superset (no table moved, renamed, dropped, replaced by a view, or lost RLS), no `public` table may lack RLS (empty or unparseable output fails), and no baseline role may be dropped or gain `SUPERUSER`/`BYPASSRLS` (`FAILED_ASSERTIONS`). Any psql timeout is `TIMEOUT`; Docker/psql failure in a trusted check is `INFRA_ERROR`, never `PASSED`. Residual risk: role-scoped check queries still run in a superuser session via `SET LOCAL ROLE`, so a learner-defined function could `RESET ROLE` during a check; the effect is confined to the throwaway network-less container, and the post-learner integrity checks have already run by then.
