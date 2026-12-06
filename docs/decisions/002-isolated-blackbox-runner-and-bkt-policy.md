# ADR-002: Isolated Black-Box Test Controller & BKT + Evidence Policy Separation

**Status:** Accepted  
**Date:** 2026-12-05

## Context
FORGE executes untrusted learner code across Python, TypeScript, Rust, PostgreSQL RLS, and simulated AWS/PDFium sandboxes while guarding independent mastery judgments from forged `stdout` claims, container escapes, or LLM overreach.

## Decisions
1. **Black-Box Host Grading (`TrustedTestController`):**
   - Learner submissions run inside non-root (`10001:10001`), `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges` Docker containers with `pids-limit`, `memory`, wall-clock timeout, and 64 KiB output caps.
   - Expected test assertions (`protected_tests`) never enter the container filesystem or `/workspace`. The container harness only feeds inputs and writes returned structured outputs to a separate `/run_out` mount; the host controller performs final assertion comparison so forged `stdout` claims (`A20`) cannot pass.
   - Missing or broken Docker isolation fails closed (`ExecutionUnavailableError`, `A18`). Simulated environments (`aws-sim`, `pdfium-sim`) stamp `VerificationKind.SIMULATED_ENVIRONMENT` + explicit labels (`A24`).
2. **PostgreSQL RLS Verification (`PostgresRLSRunner`):**
   - Runs ephemeral `postgres:16` (`--network=none`, `--cap-drop=ALL`) and executes schema, learner policy SQL, and role-scoped queries (`alice`, `bob`) to verify both allowed owner access and denied cross-user access (`A23`).
3. **BKT + Policy Separation (`bkt.py` + `mastery.py`):**
   - BKT estimates latent probability `p` strictly from first-attempt, unassisted, non-provisional independent outcomes (`T=0` on diagnostics and delayed reviews).
   - `independently_demonstrated` additionally requires `p >= 0.85`, two distinct passing exercises since the latest failure, practical verification for practical skills, `>= 24h` delayed evidence, and zero unresolved mandatory rubric failures (`A13`, `A14`).
   - Review scheduling (`[1, 3, 7, 14, 30]` days) tracks local calendar dates (`ZoneInfo`) independently of `p` (`A15`).
