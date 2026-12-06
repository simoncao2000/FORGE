# ADR-003: Agent-First Tool Surface over Stdio MCP

**Status:** Accepted (amended 2026-12-06: optional in-app model integration removed)
**Date:** 2026-12-05

## Context
Learners already work inside coding agents (Claude Code, Codex, Antigravity, OpenCode). FORGE v1 originally assumed it would teach through an in-app LLM integration, which needed credentials and duplicated what those agents already do well. What the agents cannot do is keep honest, durable learning state: verified execution, assistance history, mastery and spaced review.

## Decision
1. **External agents teach; FORGE validates and decides.** The primary V1 path is learner -> agent -> `forge mcp` (stdio) or `forge tool` (CLI) -> `ForgeService` -> SQLite. FORGE contains no in-app LLM adapter, no credential configuration, and makes no outbound model calls. *(Amendment 2026-12-06: the initial draft kept an optional in-app tutor/assessor/planner module; that module and its `model_calls` table were removed in full via migration `003_drop_model_calls.sql`.)*
2. **One tool table, peer adapters.** `forge_core/mcp/tools.py` defines 24 typed tools, each a thin wrapper over one `ForgeService` method. The MCP server (official `mcp` SDK, `MCPServer`) and the `forge tool` CLI both serve this table; FastAPI serves the same service methods to the dashboard. No adapter holds business logic. Awkward service shapes were reshaped in the service (`get_session` now returns the full handoff bundle; `regrade_attempt` and the new `propose_assessment` share `_record_regrade`).
3. **Agent attribution.** Mutating tools require an `agent_client` slug, validated in the service. Sessions store the last `agent_client` and a length-capped, untrusted `context_summary`; learning events carry `agent_client`. Any agent can resume from `forge_get_session` without shared chat history.
4. **Evidence source on every grade.** `VerificationKind` gains `model_judgment` and `learner_self_attestation`; `grades.evidence_source` records it (migration `002_agent_first.sql` backfills runner-backed grades from their run, manual regrades as self-attestation, the rest as model judgment). Agents may only propose those two sources. Proposals are provisional, so `is_bkt_eligible` excludes them and mastery cannot move; they apply only to attempts whose latest grade is still pending or provisional. Executable mastery still needs verified execution.
5. **Integrity boundary.** No tool sets mastery, accepts SQL, fabricates runs, or bypasses the hint path. Exercise reads strip solutions and hidden tests. Independent attempts refuse hints until explicitly converted to assisted. Submissions run only in the fail-closed isolated runner. Agent-written transfer exercises are stored `manual_unverified`, which `_is_practical_pass` already refuses.
6. **Portable skill.** `skills/forge/SKILL.md` encodes the teaching loop (diagnose, explain the mental model, predict, practise with progressive FORGE hints, assess, transfer, hand off) and routes all state through the tools. It states that FORGE cannot control an agent outside its tool boundary.

## Consequences
- FORGE requires zero LLM configuration or credentials; qualitative grades wait as `pending` until an external agent proposes a provisional judgment.
- The web UI is a companion dashboard showing evidence-source badges, last agent and handoff notes, with no in-app tutor UI.
- Legacy config files containing a deprecated `providers:` section still load with a deprecation warning (while still rejecting embedded secrets), and existing SQLite databases drop `model_calls` cleanly on migration `003_drop_model_calls.sql`. The first settings save rewrites `config.yaml` without the legacy `providers:` block.
- Agent behavior outside FORGE's tools is unenforceable; FORGE records consequences and labels evidence honestly instead.
- New runtime dependency: `mcp` (2.x).
