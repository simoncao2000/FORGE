# FORGE v1 Performance Measurement Report (`A31`)

## Measurement Environment
- **Measured at:** `2026-12-06T01:41:41Z`
- **Host platform:** `macOS-26.3.1-arm64-arm-64bit-Mach-O` (`arm64` Apple Silicon)
- **Python runtime:** Python `3.13.13`
- **SQLite:** `3.54.1` (with FTS5 & WAL enabled)
- **Measurement script:** `scripts/measure_perf.py` (live `uvicorn` subprocess + `ForgeService` + 1,000-skill synthetic `Scheduler.plan` run)

## Results vs `SPEC.md` §12 Acceptance Budgets

| Metric | Target Budget | Measured Value | Status |
|---|---|---|---|
| `ForgeService` init + curriculum sync | — | `0.2716 s` | Observed |
| Live `uvicorn` server cold start (`/api/v1/health`) | `< 10.0 s` | `2.1348 s` | `PASSED` |
| Idle backend process RSS (`ps -o rss=`) | `< 1024.0 MiB` (1 GiB) | `133.7 MiB` | `PASSED` |
| Daily plan computation (1,000 skills) | `< 1.0 s` | `0.0053 s` | `PASSED` |

Notes:
- Measurements exclude optional browser UI, Docker lab container execution, and optional remote LLM inference latency as specified in `SPEC.md` §12 (`A31`).
- No GPU was used or required (`cpu`/`arm64` only).
