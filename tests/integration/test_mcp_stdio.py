"""Drive the FORGE MCP server over real stdio, as an external agent would."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from forge_core.api.app import create_app
from forge_core.services import ForgeService

CORE = Path(__file__).resolve().parents[2] / "services" / "core"
QUALITATIVE_SKILL = "backend.transactions.isolation"
QUALITATIVE_EXERCISE = "backend-recall-transactions@1"
EXECUTABLE_SKILL = "fundamentals.git.diff_filter"
EXECUTABLE_EXERCISE = "fund-impl-git-diff-filter@1"


class Agent:
    def __init__(self, session: ClientSession, client: str) -> None:
        self.session = session
        self.client = client

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        result = await self.session.call_tool(tool, args)
        assert not result.is_error, result.content[0].text
        return result.structured_content or {}

    async def act(self, tool: str, **args: Any) -> dict[str, Any]:
        return await self.call(tool, agent_client=self.client, **args)

    async def error(self, tool: str, **args: Any) -> str:
        result = await self.session.call_tool(tool, args)
        assert result.is_error, f"{tool} unexpectedly succeeded"
        return result.content[0].text


def run_agent(home: Path, client: str, scenario: Callable[[Agent], Awaitable[Any]]) -> Any:
    """Start a fresh `python -m forge_core.mcp` process and run one agent's scenario against it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "forge_core.mcp"],
        env={**env, "FORGE_HOME": str(home), "PYTHONPATH": str(CORE)},
    )

    async def main() -> Any:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return await scenario(Agent(session, client))

    return asyncio.run(main())


async def _author_qualitative_skill(agent: Agent) -> None:
    await agent.act(
        "forge_upsert_skill",
        skill_id=QUALITATIVE_SKILL,
        title="Transaction Isolation",
        description="ACID properties and isolation levels.",
        track="backend",
    )
    await agent.act(
        "forge_create_exercise",
        skill_id=QUALITATIVE_SKILL,
        exercise_id="backend-recall-transactions",
        kind="recall",
        prompt="Explain atomicity and isolation in SQL transactions.",
        hints={"H1": "Think about rollback behavior.", "H4": "Atomicity ensures all-or-nothing commits."},
        rubric_criteria=["Defines atomicity", "Defines isolation"],
    )


def test_handoff_between_agents_survives_server_restart(tmp_path: Path) -> None:
    home = tmp_path / "home"

    async def agent_a(agent: Agent) -> dict[str, str]:
        # Fresh install starts completely empty.
        assert (await agent.call("forge_get_progress"))["skills"] == []
        await _author_qualitative_skill(agent)
        session = (await agent.act("forge_start_session", budget_minutes=30))["session"]
        attempt = (await agent.act("forge_start_attempt", exercise_version_id=QUALITATIVE_EXERCISE,
                                   session_id=session["session_id"]))["attempt"]
        await agent.act("forge_request_hint", attempt_id=attempt["attempt_id"], level="H1")
        submitted = await agent.act("forge_submit_attempt", attempt_id=attempt["attempt_id"],
                                    submission_content="Atomicity means all-or-nothing commits.")
        assert submitted["grade"]["result"] == "pending"
        await agent.act("forge_propose_assessment", attempt_id=attempt["attempt_id"], result="pass",
                        feedback="Correct core idea; missing isolation.")
        await agent.act("forge_record_session_context", session_id=session["session_id"],
                        context_summary="Covered atomicity with H1 hint. Next: isolation anomalies.")
        return {"session_id": session["session_id"], "attempt_id": attempt["attempt_id"]}

    ids = run_agent(home, "agent-a", agent_a)

    async def agent_b(agent: Agent) -> dict[str, Any]:
        bundle = await agent.call("forge_get_session", session_id=ids["session_id"])
        await agent.act("forge_advance_session", session_id=ids["session_id"], stage="teach")
        return bundle

    bundle = run_agent(home, "agent-b", agent_b)
    assert bundle["agent_client"] == "agent-a"
    assert bundle["context_summary"].startswith("Covered atomicity")
    assistance = bundle["assistance_history"][0]
    assert assistance["highest_hint_level"] == "H1" and assistance["hints"]
    sources = [(g["result"], g["evidence_source"], g["provisional"]) for g in bundle["assessments"]]
    assert sources == [("pending", "model_judgment", True), ("provisional", "model_judgment", True)]
    assert bundle["completed_activities"][0]["attempt_id"] == ids["attempt_id"]

    # The dashboard's HTTP API reads the same agent-recorded progress.
    client = TestClient(create_app(ForgeService(forge_home=home)))
    session = client.get(f"/api/v1/sessions/{ids['session_id']}").json()
    assert session["agent_client"] == "agent-b"
    assert session["session"]["stage"] == "teach"
    evidence = client.get("/api/v1/evidence").json()
    assert {g["evidence_source"] for g in evidence["grades"]} == {"model_judgment"}
    agents = {e["payload"].get("agent_client") for e in evidence["events"]}
    assert "agent-a" in agents


def test_invalid_evidence_and_integrity_boundaries(tmp_path: Path) -> None:
    async def scenario(agent: Agent) -> None:
        tools = (await agent.session.list_tools()).tools
        names = {t.name for t in tools}
        assert all(name.startswith("forge_") for name in names)
        for tool in tools:
            props = set(tool.input_schema.get("properties", {}))
            assert not props & {"p", "policy_state", "mastery", "sql", "verification_kind", "outcome"}

        await _author_qualitative_skill(agent)
        session = (await agent.act("forge_start_session"))["session"]
        attempt = (await agent.act("forge_start_attempt", exercise_version_id=QUALITATIVE_EXERCISE,
                                   session_id=session["session_id"], mode="independent"))["attempt"]
        aid = attempt["attempt_id"]
        assert "submit it through FORGE" in await agent.error(
            "forge_propose_assessment", agent_client="agent-a", attempt_id=aid, result="pass", feedback="ok")
        assert "Convert this independent attempt" in await agent.error(
            "forge_request_hint", agent_client="agent-a", attempt_id=aid, level="H4")

        await agent.act("forge_submit_attempt", attempt_id=aid, submission_content="answer")
        assert "cannot claim" in await agent.error(
            "forge_propose_assessment", agent_client="agent-a", attempt_id=aid, result="pass",
            feedback="ok", evidence_source="verified_execution")
        assert "Unknown attempt" in await agent.error(
            "forge_propose_assessment", agent_client="agent-a", attempt_id="att-nope", result="pass", feedback="ok")
        await agent.error("forge_propose_assessment", agent_client="agent-a", attempt_id=aid, result="pass",
                          feedback="x" * 8001)
        await agent.error("forge_start_session", agent_client="Not A Slug")

        exercise = (await agent.call("forge_get_attempt", attempt_id=aid))["exercise"]
        assert "solution_ref" not in exercise
        assert "protected_tests" not in exercise
        assert "reference_solution" not in exercise
        assert "hints" not in exercise

        await agent.act("forge_complete_session", session_id=session["session_id"], context_summary="done")
        assert "closed" in await agent.error(
            "forge_propose_assessment", agent_client="agent-a", attempt_id=aid, result="pass", feedback="ok")

    run_agent(tmp_path / "home", "agent-a", scenario)


def test_isolated_coding_assessment_through_mcp(tmp_path: Path) -> None:
    probe = ForgeService(forge_home=tmp_path / "probe")
    if not probe.get_isolation_ready(refresh=True):
        pytest.skip("BLOCKED: Docker isolation or runner images unavailable; isolated MCP run not executed.")

    solution = (
        "def solve(data):\n"
        "    return [line[1:] for line in data['lines'] if line.startswith('+') and not line.startswith('+++')]\n"
    )

    async def scenario(agent: Agent) -> dict[str, Any]:
        await agent.act(
            "forge_upsert_skill",
            skill_id=EXECUTABLE_SKILL,
            title="Git Diff Filtering",
            description="Extract added lines from unified diffs.",
            track="fundamentals",
        )
        created = await agent.act(
            "forge_create_exercise",
            skill_id=EXECUTABLE_SKILL,
            exercise_id="fund-impl-git-diff-filter",
            kind="implementation",
            prompt="Return added lines without leading '+' (excluding '+++').",
            runner="python",
            starter_files={"solution.py": "def solve(data):\n    return []\n"},
            public_tests=[
                {"id": "p1", "input_json": {"lines": ["+++ b/x.py", "+a = 1", "-b = 2"]}, "expected_json": ["a = 1"]}
            ],
            hidden_tests=[
                {"id": "h1", "input_json": {"lines": ["+x", " ctx", "+y"]}, "expected_json": ["x", "y"]}
            ],
            reference_solution={"solution.py": solution},
        )
        assert "protected_tests" not in created
        assert "reference_solution" not in created
        assert "hints" not in created

        attempt = (await agent.act("forge_start_attempt", exercise_version_id=EXECUTABLE_EXERCISE,
                                   mode="independent", self_attestation="independent"))["attempt"]
        return await agent.act("forge_submit_attempt", attempt_id=attempt["attempt_id"],
                               submission_content=solution)

    result = run_agent(tmp_path / "home", "codex", scenario)
    assert result["run"]["verification_kind"] == "verified_execution"
    assert result["run"]["outcome"] == "passed"
    assert result["run"]["test_author"] == "codex"
    assert result["grade"]["evidence_source"] == "verified_execution"
    assert result["grade"]["provisional"] is False
