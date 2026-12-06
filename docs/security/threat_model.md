# FORGE v1 Threat Model

## Scope and Assets

FORGE runs locally for a single engineer on macOS (Apple Silicon) or Linux (with cross-platform path support for Windows). High-value assets:

- **Learner repositories**: original local Git working trees and sensitive files (`.env*`, `*.pem`, `*.key`, credentials).
- **Evidence ledger and derived state**: SQLite database (`learning_events`, `attempts`, `grades`, `mastery_views`, `reviews`, `decisions`).
- **Assessment integrity**: protected test bundles, rubrics, and answer keys (`solution_ref`) used in independent mode.
- **Local configuration and exports**: prevent credentials from being stored in config files, SQLite records, or portfolio exports.
- **Host environment**: local filesystem, network, and CPU/RAM outside lab sandboxes.

## Trust Boundaries

1. **Loopback UI/CLI <-> Core Service**: localhost binding, origin validation, CSRF checks on state-changing HTTP operations, and an unguessable local session token (`SPEC.md` §9).
2. **Core Service <-> External Agents (`forge mcp` / `forge tool`)**: validated `agent_client` slugs, schema validation of untrusted qualitative proposals and handoff summaries, provisional-only agent grades, and strict refusal to set mastery, claim verified execution, or override runner-decided grades.
3. **Core Service <-> Repository & Web Sources (`SourceIndex`)**: allowlisted roots, exclusion rules, symlink-outside-root rejection, opt-in HTTP(S) retrieval with SSRF guards, and prompt-injection data framing.
4. **Lab Controller <-> Isolated Runner (`Runner`)**: container/VM boundary with `--network=none`, non-root user, read-only base image, dropped Linux capabilities, bounded CPU/memory/PIDs/wall-time/output, and black-box evaluation on the host.
5. **Core Service <-> SQLite Persistence (`Database`, `EvidenceStore`)**: parameterized SQL queries, `PRAGMA foreign_keys = ON`, `PRAGMA secure_delete = ON`, immutable submitted attempts, and sanitized FTS5 queries.

## Threats and Controls

| Threat | Boundary | Control in v1 | Verification Gate |
|---|---|---|---|
| Prompt injection in repo files, comments, PDFs, or fetched docs | `SourceIndex` / Agent boundary | Wrap retrieved text as untrusted `<untrusted_data>`; reject agent `verified_execution` claims and refuse overriding runner-decided grades | A05, A22 |
| Secrets leaked in config files or repo/portfolio exports | `config.py` / `SourceIndex` / `export` | Reject embedded credential keys (`FORBIDDEN_SECRET_KEYS`) in `load_config`; exclude `.env*`, `*.pem`, `*.key` during indexing; redact secrets in handoff and portfolio exports | A04, A27, unit tests |
| Symlink traversal or mutation of learner's repo | Repo indexer / Lab | Reject symlinks resolving outside repo root; read-only snapshot indexing; copy only allowlisted fixtures into disposable lab workspaces | A04, A17 |
| Untrusted learner code escaping sandbox or exhausting host | `Runner` | Fail closed if container isolation check fails; `--network=none` enforced in `RunnerConfig`; non-root, cap-drop, memory/PID/time/output limits | A17, A18, A19 |
| Forged pass claims via learner `stdout` or protected test tampering | Test controller | Host `TrustedTestController` grades black-box test results independently of `stdout`; protected suites are never mounted into writable learner workspaces | A20 |
| Tampering with submitted attempts or double-counting retries | `ForgeRepository` / `EvidenceStore` | Lock `submission_content`, `submission_hash`, and `mode` once submitted (`StateTransitionError`); deduplicate via `idempotency_key`; supersede rather than mutate grades | A12 |
| FTS5 query injection or parser crash | `ForgeRepository` | `_sanitize_fts5_query` strips null bytes and quotes literal tokens before `MATCH ?` | Unit tests |
| SSRF or unauthorized network fetch during doc retrieval | `SourceIndex` | Require explicit opt-in; permit public HTTP(S) only, blocking loopback/private/link-local targets with size and timeout caps | A05 |
| Residual data after learner/project deletion | `EvidenceStore` | `PRAGMA secure_delete = ON`; `delete_scope` removes scoped events/artifacts/FTS rows atomically and rebuilds derived views via `replay` | A29 |
| Corrupt backup overwriting live state | `EvidenceStore` | `backup()` writes via `sqlite3.Connection.backup()` + `os.replace()`; `restore()` verifies non-empty file and `PRAGMA integrity_check == [("ok",)]` before replacing target and removing stale `-wal`/`-shm` sidecars | A28 |
