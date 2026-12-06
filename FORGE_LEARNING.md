# FORGE_LEARNING.md — Learning Handoff Contract Template

Use this template alongside `AGENTS.md` when delegating a real ticket to an external coding agent (Claude Code, Codex, OpenCode) while preserving your own engineering ownership (`SPEC.md` §8.3).

## 1. Ticket & Context

- **Project / Snapshot**: `<project-id> @ <commit-sha>`
- **Problem Statement**: `<concise description of the bug or feature>`
- **Relevant FORGE Skill IDs**: `<e.g., frontend.perf.cache-keys, systems.pdfium.handles>`

## 2. Learner Predictions (Complete Before Agent Runs)

- **Expected Root Cause / Mechanism**: `<your hypothesis before seeing generated code>`
- **Files / Boundaries Expected to Change**: `<list of permitted paths>`
- **Failure Mode to Watch For**: `<what breaks if ownership/invalidation/edge cases go wrong>`

## 3. Architecture Decision

- **Question**: `<key design choice>`
- **Chosen Option**: `<selected approach>`
- **Alternatives Considered**: `<rejected options>`
- **Rationale**: `<why this boundary/design is right>`

## 4. Constraints for the Coding Agent

- Modify ONLY files inside the permitted paths listed above.
- Do not silently widen scope, disable tests, or bypass validation/security checks.
- Report exact files edited and exact commands/tests actually executed; never claim unrun checks passed.
- Keep diffs small and explain non-obvious invariants so the author can review and verify independently.

## 5. Post-Implementation Verification & Transfer Checklist

- [ ] Import commit or diff into FORGE (`forge import-diff <project-id> --commit <sha>`).
- [ ] Review the diff line by line and compare actual changes against your Section 2 predictions.
- [ ] Complete the FORGE post-implementation transfer task independently (no tutor hints or generated code).
- [ ] Record outcome and schedule delayed review in FORGE.
