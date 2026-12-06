# FORGE v1 Requirement-to-Test Traceability Matrix (`A01`–`A32`)

Maps every acceptance gate in `SPEC.md` §12 to verified automated tests. Skipped external-credential checks are reported as `BLOCKED`, never `PASSED`.

| Gate | Requirement Summary | Verified Test Mapping | Preconditions / Runtime | Status |
|---|---|---|---|---|
| `A01` | Local operation with no in-app LLM integration, FTS5 retrieval, pending qualitative flow | `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py::test_a01_local_operation_without_model_provider` | Offline local | `PASSED` |
| `A02` | External agent drives a learning loop through `forge mcp` / `forge tool` with provisional proposals and handoff | `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py::test_a02_external_agent_drives_loop_through_tool_contract` | Offline local | `PASSED` |
| `A03` | Malformed agent proposals or invalid slugs rejected with zero phantom state | `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py::test_a03_malformed_agent_proposal_leaves_no_phantom_state` | Offline local | `PASSED` |
| `A04` | Read-only repo import rejecting external symlinks & excluding/redacting secrets | `tests/conformance/test_a04_a26_a27_projects_export.py::test_a04_readonly_repo_import_excludes_symlinks_and_secrets` | Git CLI | `PASSED` |
| `A05` | Prompt injection in repo/doc text treated as untrusted data; SSRF IP blocks | `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py::test_a05_prompt_injection_data_only` | Offline local | `PASSED` |
| `A06` | Reject cyclic and missing prerequisite curriculum packs | `tests/conformance/test_a06_to_a16_learning.py::test_a06_curriculum_rejects_cyclic_and_missing_prerequisites` | Offline local | `PASSED` |
| `A07` | Independent attempt blocks hints unless explicitly converted to assisted | `tests/conformance/test_a06_to_a16_learning.py::test_a07_independent_attempt_blocks_hint_unless_explicitly_converted` | Offline local | `PASSED` |
| `A08` | Passing a revealed item logs assisted success with zero BKT/gate credit | `tests/conformance/test_a06_to_a16_learning.py::test_a08_passed_revealed_task_recorded_assisted_no_bkt_or_gate` | Offline local | `PASSED` |
| `A09` | BKT correct practice from `p0=0.25` -> posterior `0.60`, `p=0.648` | `tests/conformance/test_a06_to_a16_learning.py::test_a09_bkt_correct_independent_practice_from_default` | Offline local | `PASSED` |
| `A10` | BKT incorrect practice from `p0=0.25` -> posterior `0.04`, `p=0.1552` | `tests/conformance/test_a06_to_a16_learning.py::test_a10_bkt_incorrect_independent_practice_from_default` | Offline local | `PASSED` |
| `A11` | Pure diagnostic uses `T=0` -> `p=0.60` | `tests/conformance/test_a06_to_a16_learning.py::test_a11_bkt_diagnostic_t_zero` | Offline local | `PASSED` |
| `A12` | Idempotent retry and regrade supersede without double counting | `tests/conformance/test_a06_to_a16_learning.py::test_a12_retry_and_regrade_no_double_count_deterministic_replay` | Offline local | `PASSED` |
| `A13` | High `p` without delayed independent evidence does not grant demonstrated status | `tests/conformance/test_a06_to_a16_learning.py::test_a13_high_p_without_delayed_independent_evidence_not_demonstrated` | Offline local | `PASSED` |
| `A14` | Two distinct passes + delayed practical -> demonstrated; failure resets streak | `tests/conformance/test_a06_to_a16_learning.py::test_a14_two_distinct_passes_delayed_practical_and_subsequent_failure_reset` | Offline local | `PASSED` |
| `A15` | Spaced review advance/reset/overdue, DST transitions, timezone changes | `tests/conformance/test_a06_to_a16_learning.py::test_a15_spaced_review_advancement_reset_assisted_overdue_dst_and_timezone_change` | Offline local | `PASSED` |
| `A16` | Budgeted daily plan, override, 1,000-skill planning `< 1.0s` | `tests/conformance/test_a06_to_a16_learning.py::test_a16_daily_plan_within_budget_override_and_1000_skill_latency` | Offline local | `PASSED` |
| `A17` | Isolated container blocks host read, network, fork storm, timeout, stdout flood | `tests/conformance/test_a17_to_a21_runner.py::test_a17_isolation_and_limits` | Docker + `forge-runner-polyglot:v1` | `PASSED` |
| `A18` | Missing isolation runtime disables execution; manual fallback marked unverified | `tests/conformance/test_a17_to_a21_runner.py::test_a18_missing_isolation_fails_closed` | Offline local | `PASSED` |
| `A19` | Quarantine rejects shell-template escape, traversal, failing ref, passing negative | `tests/conformance/test_a17_to_a21_runner.py::test_a19_quarantine_rejects_defective_and_malicious_labs` | Docker | `PASSED` |
| `A20` | Forged `stdout` success output ignored by black-box test controller | `tests/conformance/test_a17_to_a21_runner.py::test_a20_forged_stdout_cannot_pass` | Docker | `PASSED` |
| `A21` | Infrastructure failure preserves retryable `evaluation_failed` state with zero BKT penalty | `tests/conformance/test_a17_to_a21_runner.py::test_a21_infra_error_preserves_retryable_state` | Offline local | `PASSED` |
| `A22` | Agent judgment cannot claim `verified_execution` or override deterministic runner-decided grades | `tests/conformance/test_a01_a02_a03_a05_a22_agent_boundary.py::test_a22_agent_judgment_cannot_claim_or_override_verification` | Offline local | `PASSED` |
| `A23` | Postgres RLS lab verified with allowed owner (`alice`) and denied cross-user (`bob`) | `test_a23_postgres_rls_owner_and_cross_user` & `test_a23_postgres_rls_pack_fixture_and_two_user_contract` | Docker + `postgres:16` | `PASSED` |
| `A24` | Simulated AWS/PDFium badges vs optional real `pypdfium2` execution on `sample.pdf` | `test_a24_simulated_and_real_pdfium_labels` & `test_a24_simulated_labels_vs_real_pypdfium2_execution` | Docker + `pypdfium2` | `PASSED` |
| `A25` | Rust exercises compile and fail negative mutations inside isolated Rust container | `test_ts_and_a25_rust_blackbox_execution` & `test_a25_rust_solutions_compile_and_verify_negative_mutations` | Docker + `forge-runner-rust:v1` | `PASSED` |
| `A26` | Learning handoff export and read-only diff import preserving learner decisions | `tests/conformance/test_a04_a26_a27_projects_export.py::test_a26_handoff_and_diff_import_workflow` | Git CLI | `PASSED` |
| `A27` | Portfolio evidence export cites concrete evidence IDs and redacts secrets | `tests/conformance/test_a04_a26_a27_projects_export.py::test_a27_portfolio_export_citations_and_redaction` | Offline local | `PASSED` |
| `A28` | Mid-session restart recovery and atomic backup/restore consistency | `tests/conformance/test_a28_a29_a31_system.py::test_a28_restart_mid_session_and_backup_restore` | SQLite local | `PASSED` |
| `A29` | Scoped learner/project/skill deletion removes records and rebuilds derived views | `tests/conformance/test_a28_a29_a31_system.py::test_a29_scoped_deletion_rebuilds_views` | SQLite local | `PASSED` |
| `A30` | ML Learning Lab BKT trace and chronological seeded classifier vs baselines (`synthetic=true`) | `tests/conformance/test_a23_a24_a25_a30_packs.py::test_a30_ml_learning_lab_reproducibility_and_leak_free_metrics` | NumPy + scikit-learn | `PASSED` |
| `A31` | Local cold start `< 10s`, idle server RSS `< 1024 MiB`, 1,000-skill plan `< 1.0s` | `tests/conformance/test_a28_a29_a31_system.py::test_a31_performance_budgets` + `scripts/measure_perf.py` | Local host | `PASSED` |
| `A32` | Keyboard-only navigation, accessible labels, non-color-only badges, lesson/export UI flow | `apps/web/src/__tests__/a11y.test.tsx` (Vitest + Testing Library) | Node + `pnpm` | `PASSED` |

Additional Property, Unit & Integration Suites:
- `tests/unit/test_agent_first.py` (10 checks: agent slug validation, pending qualitative flow, proposal bounds, transfer exercise unverified boundary, handoff bundle, migrations `002` and `003`, `forge tool` CLI)
- `tests/unit/test_config.py` (31 checks: secret exclusion, legacy deprecated section warning, timezone, `G+S<1`, runner network lock, policy hash)
- `tests/unit/test_storage_and_events.py` (9 checks: SQLite pragmas, 14 active entities, FTS5, immutability, backup/restore, scoped delete)
- `tests/unit/test_learning_engine.py` (17 checks including 5 Hypothesis property suites: BKT bounds/monotonicity, DAG acyclicity, replay determinism, scheduler budget bounds)
- `tests/integration/test_api_and_cli.py` (2 end-to-end checks: CSRF/Origin security, HTTP workflows, CLI commands)
- `tests/integration/test_mcp_stdio.py` (3 end-to-end stdio MCP checks: restart handoff, integrity boundary, isolated Docker run)
