# Changelog

All notable changes to FORGE are documented in this file.

## [1.2.1] - 2026-12-07

### Added
- **Single-command `npx` launcher (`package.json`, `bin/forge-mentor.mjs`):** zero-dependency Node launcher (`npx -y github:simoncao2000/FORGE` / `npx forge-mentor`) supporting install + automatic agent wiring, `--with-runners`, `--version-tag`, `--wheel`, and `uninstall` (`--purge-data`, `--remove-runners`) across macOS, Linux, and Windows, plus optional `publish-npm` job in `.github/workflows/release.yml`.
- **Automatic agent setup (`forge setup`):** detects installed coding agents (`claude-code`, `codex`, `opencode`, `antigravity`) and configures both their MCP registration (`claude mcp add`, `codex mcp add`, `opencode.json`, `mcp_config.json`) and portable `SKILL.md` without overwriting existing entries or touching malformed configs. `scripts/install.sh` and `scripts/install.ps1` now run `forge setup` automatically after `forge init` (opt out with `FORGE_NO_SETUP=1`) and support `FORGE_WITH_RUNNERS=1`.
- **Clean uninstallation (`forge uninstall`, `forge skill --uninstall`, `scripts/uninstall.sh`, `scripts/uninstall.ps1`):** disconnects FORGE MCP registrations and `SKILL.md` across agents cleanly and removes the `forge-mentor` package (`uv`/`pipx`/venv). Preserves `FORGE_HOME` learner data and Docker images by default; adds opt-in `--purge-data` / `FORGE_PURGE_DATA=1` and `--remove-runners` / `FORGE_REMOVE_RUNNERS=1` flags, with dry-run preview when `--yes` is omitted on the CLI.

## [1.2.0] - 2026-12-07

### Added
- **Zero-clone packaging & one-line installers:** `scripts/build_release.py` builds a self-contained wheel (`forge-mentor`) bundling SQL migrations, the built `apps/web` dashboard (`web_dist/`), `SKILL.md`, runner Dockerfiles (`docker/`), and test fixtures (`content/fixtures/`). Added `scripts/install.sh` (macOS/Linux) and `scripts/install.ps1` (Windows) with SHA-256 verification and `uv`/`pipx`/venv support, plus `.github/workflows/release.yml` to build, smoke-test outside the repo, and publish tagged GitHub Releases.
- **User setup CLI commands:** added `forge --version`, `forge skill [--install claude-code|codex|opencode|antigravity | --out PATH]`, and `forge runners build [--with-postgres] [--no-cache] [--manifest PATH]` so installed users never need to clone the repository.
- **Dashboard rebuild ("quiet ledger"):** new agent-first web UI on pinned Astryx (`@astryxdesign/core` 0.7.19, `@stylexjs/stylex` 0.19.2) behind `apps/web/src/ui/`. Views: Overview, Activity (live-polling timeline), Skill map (prerequisite DAG plus outline), Mastery & gaps, Reviews (month calendar), Projects with session history, Evidence with portfolio export, Settings. Light/dark themes, keyboard shortcuts, empty states with copyable agent prompts. Unassessed skills show as unassessed, never 0%.
- **Agent-authored curriculum (empty by default):** New installs start with `0` skills and `0` exercises; SQLite is the sole curriculum store ([ADR-004](docs/decisions/004-agent-authored-curriculum.md), migration `004_agent_authored_curriculum.sql`).
- **Curriculum authoring tools (`forge mcp` / `forge tool`, 31 tools total):** `forge_upsert_skill`, `forge_add_prerequisite`, `forge_remove_prerequisite`, `forge_create_exercise` (quarantined via `validate_exercise_quarantine`, hash-frozen tests, immutable once attempts exist, superseding versions), `forge_set_learning_objectives`, `forge_list_activity`, and `forge_list_sessions`.
- **Evidence attribution for agent-authored tests:** Learner code passing agent-authored frozen tests in verified isolation records `verified_execution` with `test_author` attached to runs, grades, events, and portfolio exports.
- **Safe preloaded content migration:** `forge content purge-preloaded` (`--dry-run` default, `--yes` writes an atomic backup via `backup_data`, deletes untouched legacy rows, preserves all rows with learner history marked `legacy_pack`, idempotent).
- **Dashboard read endpoints:** `GET /api/v1/activity` (paged, newest first), `GET /api/v1/sessions` (paged, newest first), and `GET /api/v1/agent/status`.

### Removed
- Dashboard exercise workspace, interview arena, ML lab view (synthetic data), project mutation UI, i18n table, and their client methods. Solving and grading happen in the agent.

### Fixed
- **Postgres runner round 9 (learner may only add RLS state):** changing or removing trusted triggers, rules, policies, constraints, columns, grants, or seed rows now fails the run; expected denials require SQLSTATE `42501`; denied actor `update`/`delete` cases expect zero affected rows, so honest owner policies pass; learner-caused errors and self-terminated sessions are no longer reported as `INFRA_ERROR`.
- **Postgres runner round 8 (check isolation & object-creation lockdown):** step-4 verification checks now connect directly as each non-superuser test role instead of `postgres` + `SET LOCAL ROLE` (refusing superuser check roles), so `RESET ROLE` inside a check cannot reach superuser, run `COPY TO PROGRAM`, or bypass `FORCE ROW LEVEL SECURITY`. Revoked `CREATE` on `public` and every user schema plus `TEMPORARY` on the database from `PUBLIC` and `forge_learner` so learner SQL can no longer create shadowing functions/aggregates/views/temp objects, and schema-qualified every builtin and cast in check wrappers (`pg_catalog.json_agg`, `pg_catalog.row_to_json`, `pg_catalog.json_build_array`, `pg_catalog.json_build_object`, `pg_catalog.count`). Step-4 Docker/connection errors (`rc == 2`, `rc == 125`, or any exit outside `0`/`3`) now return `INFRA_ERROR` instead of passing `expect_error=True` or reporting assertion failures, and only genuine SQL errors (`rc == 3` under `ON_ERROR_STOP=1`) count as denials. RLS-off verification now covers all non-system schemas and requires every baseline table to have RLS enabled; baseline/post snapshots also reject learner-added triggers (`pg_trigger`) and rewrite rules (`pg_rewrite`); NUL bytes in learner SQL fail early with `COMPILE_ERROR` before any `psql` call; and `_translate_actor_case` `op == "insert"` with `allowed=True` executes raw DML directly instead of wrapping it in `FROM (INSERT ...) _q`. See [ADR-004](docs/decisions/004-agent-authored-curriculum.md).
- **Postgres runner round 7 (least privilege):** learner SQL now runs as a dedicated `forge_learner` role (`NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION`, no `CREATE` on the database, owner of the exercise tables, `CREATE` on `public`) instead of `postgres`, and is sent via `psql -c` so backslash meta-commands (`\c`, `\!`) cannot regain superuser. This closes the `ALTER ROLE postgres IN DATABASE ... SET search_path` fake-`pg_class` hijack and the `pg_sleep` variant. Every trusted snapshot/post-check runs as superuser in a fresh session with `search_path = pg_catalog, pg_temp` and schema-qualified catalog names; the baseline now covers every user table (not only RLS-enabled ones) plus roles, so the view cheat no longer passes when the schema creates tables without RLS. Post-check timeouts return `TIMEOUT`, trusted-check infrastructure failures return `INFRA_ERROR` (never `PASSED`), and an empty or unparseable public-table RLS count fails instead of counting as 0. `validate_relative_path` rejects segments ending in `.`; the a17 cancel test removes leftover `forge-run-att-a17-cancel-*` containers. See [ADR-004](docs/decisions/004-agent-authored-curriculum.md).
- **Quarantine round 6:** Python CLI-case subprocess (`_run_cli_case`) now runs isolated (`python3 -I`, `PYTHONPATH` stripped) via a stdlib-first bootstrap so workspace `sitecustomize.py`, stdlib-named files, and simulator overrides (`aws_sim.py`) can no longer hijack startup or shadow stdlib/controller modules; `reject_casefold_duplicates` now rejects file-vs-directory prefix collisions (`a` vs `a/b.py`) and case-folded parent directory collisions (`dir/a.py` vs `Dir/b.py`); `PostgresRLSRunner` snapshots schema-protected RLS tables and non-owner roles before learner SQL and fails closed if a table is moved/renamed/replaced with a view, RLS is disabled, or role privileges are escalated. See ADR-004.
- **Quarantine round 5:** Python harness runs isolated (`python3 -I`, workspace paths appended after stdlib) so a workspace `copy.py` cannot hijack it; the no-op probe runs without the starter overlay; case-insensitive duplicate paths are rejected; exercise and submission paths must be canonical `[A-Za-z0-9._-]` segments and the rust runner shell-quotes its entry path (shell injection); submission limits apply after the starter overlay; migration 008 treats whitespace-only starter code as empty. See ADR-004.
- **Agent-exercise quarantine redesigned around invariants:** shape checks before any run, learner runs always overlay `starter_files` (a submission can no longer delete a starter file), and the starter plus a runner-specific no-op must both fail on assertions (a crash no longer proves the tests discriminate). Migration 008 no longer marks legacy manual exercises with an empty `starter_code`; the Activity view ignores stale polls and resets load-more state on reload. See ADR 004.
- **Quarantine entry-file bypass:** executable workspaces must include `file_allowlist[0]` (reference, starter, and submissions), quarantine asserts both runs use the same entry file, and quarantine workspaces are always cleaned up.
- **Legacy downgrade marker:** migration `008_downgraded_legacy_marker.sql` sets `quarantine_status='downgraded_legacy'` (also covers legacy transfer and test-less executable exercises); interview scenario and topic selection now skip them.
- **`start_session(topic=...)`** re-verifies the topic inside the write transaction even when the plan is empty.

- Quarantine always runs the starter as a required failing case for agent exercises; `negative_solution` no longer bypasses it.
- `submit_attempt` validates the file allowlist before locking, keeps every file for retries, marks attempts `evaluation_failed` on any runner error, and compares to starter after the state check ignoring whitespace. Migrations 006/007 repair stuck attempts, protect pre-004 transfer exercises from purge, and store multi-file submissions.
- Downgraded legacy executable exercises are no longer recommended; prerequisite, objective and session writes re-check ids inside their transactions.
- **Curriculum integrity:** agent-authored executable exercises must fail on their unsolved starter (no vacuous suites minting verified mastery) and unchanged-starter submissions are rejected; purge recomputes its keep-set inside the write transaction, keeps referenced prerequisites/objectives/task-plan skills, and skips the backup when nothing would be deleted; failed `prepare` no longer strands attempts in `evaluating`; concurrent `add_prerequisite` cycle check runs under the write lock; test-case size and `file_allowlist` count are capped; migration `005` backfills `origin='agent'` and downgrades unrunnable legacy exercises to manual.
- Excluded `hints` (alongside hidden tests and reference solutions) from `_public_exercise_dict` so hints are only accessible via `request_attempt_hint`.
- Blocked `save_draft`, `request_attempt_hint`, and `submit_attempt` on closed sessions.
- Restricted `propose_assessment` strictly to qualitative (`manual`) exercises.
- Bounded tool inputs (`record_decision`, `add_project`/`refresh_project`, `assessment_kind`, qualitative `submission_files`), added `agent_client` to `SOLUTION_REVEALED` events, and preserved string-typed arguments in `forge tool`.
- Removed hardcoded pack track filters and zero-denominator `0%` clamping in `apps/web`.

### Removed
- **Preloaded curriculum packs:** deleted `content/packs/`, `load_curriculum`, `check_content_migration`, and automatic startup pack syncing (retained `content/fixtures/` for the Section 7.5 ML lab and `pypdfium2` fixture).
- **In-app LLM integration:** deleted `services/core/forge_core/tutoring/`, `POST /api/v1/tutor/ask`, `ModelCall`, `ProviderError`, `BudgetExceededError`, `live_provider` pytest marker, and all in-app tutor/credential UI and configuration. FORGE makes zero outbound LLM calls; teaching, qualitative proposals, and transfer exercises come exclusively from external agents over `forge mcp` / `forge tool` ([ADR-003](docs/decisions/003-agent-first-mcp.md)).
- **`model_calls` table:** dropped via migration `003_drop_model_calls.sql` while keeping all learner, session, attempt, grade, and event ledger data intact.

### Changed
- Legacy config files containing a deprecated `providers:` section still load with a `UserWarning` (while continuing to reject embedded secret keys).
- **Breaking (API):** `PUT /api/v1/settings` with a `providers` field now returns 422, and `POST /api/v1/tutor/ask` returns 404.
- Conformance gates `A01`, `A02`, `A03`, and `A22` now verify local zero-LLM operation, external agent tool loops, malformed proposal rejection, and verification-source integrity (`tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py`).

## [1.1.0] - 2026-12-05

Agent-first release: the learner's coding agent teaches; FORGE validates and decides ([ADR-003](docs/decisions/003-agent-first-mcp.md)).

### Added
- **Stdio MCP server (`forge mcp`, `python -m forge_core.mcp`):** 24 typed `forge_*` tools, each a thin wrapper over one `ForgeService` method, built on the official `mcp` SDK.
- **`forge tool` CLI:** calls the same tool table from the shell with JSON output, for agents without MCP.
- **Agent attribution and handoff:** mutating tools take a validated `agent_client`; sessions store the last agent and a capped, untrusted `context_summary`; learning events record the agent; `get_session` returns objectives, completed activities, assistance history, and assessments so another agent can resume.
- **Evidence sources:** `VerificationKind` adds `model_judgment` and `learner_self_attestation`; every grade stores `evidence_source` (migration `002_agent_first.sql` backfills existing rows).
- **Agent proposals:** `propose_assessment` stores provisional judgments that never move mastery and rejects `verified_execution` claims; `propose_transfer_exercise` stores unverified exercises.
- **Portable skill (`skills/forge/SKILL.md`)** and per-agent setup guide (`docs/agents/SETUP.md`).

### Changed
- Qualitative submissions no longer require a provider: without one they wait as `pending` for an agent proposal.
- Closed sessions reject stage changes, new attempts, notes, and proposals.
- `regrade_attempt` and proposals share one grade-recording path.
- Web UI repositioned as a companion dashboard: evidence-source badges, last agent and handoff note, and the in-app tutor shown only when a provider is configured (the offline banner and offline tutor box are removed).
- SPEC §2.0 makes agent-first use the primary V1 experience; the in-app provider is optional.

## [1.0.0] - 2026-12-05

Initial v1 release implementing [SPEC.md](SPEC.md).

### Added
- **Persistence & Event Ledger (`services/core/forge_core/storage/`):** SQLite WAL + FTS5 schema covering all 15 durable entities (`001_initial.sql`), idempotent `EvidenceStore`, deterministic replay, atomic backup/restore, and scoped deletion (`A28`, `A29`).
- **Deterministic Learning Engine (`services/core/forge_core/learning/`):** Acyclic curriculum DAG loader & migration checker (`A06`), Bayesian Knowledge Tracing (`A09`–`A11`), independent mastery policy gate (`A13`, `A14`), progressive hint FSM (`H0`–`H4`, `A07`, `A08`), `ZoneInfo` DST-safe spaced review & priority scheduler (`A15`, `A16`), Section 14 evaluation report, and reproducible Section 7.5 ML Learning Lab (`A30`).
- **Retrieval & Grounded Tutoring (`services/core/forge_core/retrieval/`, `tutoring/`):** SQLite FTS5 search, SSRF-guarded opt-in doc fetcher, `<untrusted_data>` prompt-injection framing (`A05`), `ModelProvider` gateway (`Fake`, `OpenAICompatible`, `Anthropic`, bounded retries, budgets, cancel), and `Tutor` / `CurriculumPlanner` / `Assessor` with citation checks and deterministic-test precedence (`A01`–`A03`, `A22`).
- **Isolated Lab Runner (`services/core/forge_core/runner/`, `docker/`):** Fail-closed Docker execution (`--network=none --read-only --cap-drop=ALL --user 10001:10001`), host-side `TrustedTestController` ignoring forged `stdout` (`A17`–`A21`), `postgres:16` two-user RLS runner (`A23`), Rust black-box compiler/runner (`A25`), and quarantine validator (`A19`).
- **Project-Aware Learning & Portfolio Export (`services/core/forge_core/projects/`, `export/`):** Read-only Git indexer rejecting external symlinks and redacting secrets (`A04`), Markdown handoff export, read-only diff import (`A26`), and cited Markdown/JSON portfolio export (`A27`).
- **Curriculum Content (`content/packs/`):** 8 v1 curriculum packs (`50` skills, `18` quarantined executable/simulated/Postgres/Rust/PDFium exercises) with bilingual `en` / `vi` conceptual prompts and explicit simulation labels (`A24`).
- **FastAPI Server, CLI & Web UI (`services/core/forge_core/api/`, `cli/`, `apps/web/`):** Loopback + CSRF/session-hardened REST API, full `forge` CLI including `forge doctor` and `forge verify`, and keyboard/ARIA-tested React 19 + TypeScript + Vite SPA across all 5 surfaces (`A31`, `A32`).
