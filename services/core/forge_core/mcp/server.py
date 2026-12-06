"""Local stdio MCP server exposing FORGE's tool table to external agents."""

import functools
import inspect
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import validate_call

from forge_core import __version__
from forge_core.errors import ForgeError
from forge_core.mcp.tools import READ_ONLY_TOOLS, TOOLS
from forge_core.services import ForgeService

INSTRUCTIONS = (
    "FORGE is the learner's source of truth for progress, mastery, evidence, hints, and spaced review. "
    "New installs start empty: author skills, prerequisites, exercises, and learning objectives through FORGE "
    "tools from the learner's goals before teaching. You teach; FORGE validates and decides. Route every hint, "
    "submission, and assessment through these tools, pass your agent_client slug on every mutating call, and "
    "leave a context summary so another agent can resume. You cannot set mastery or fabricate verified execution."
)


def _publish_signature(wrapper: Callable[..., Any], signature: inspect.Signature,
                       annotations: dict[str, Any]) -> Callable[..., Any]:
    del wrapper.__wrapped__  # type: ignore[attr-defined]
    wrapper.__signature__ = signature  # type: ignore[attr-defined]
    wrapper.__annotations__ = annotations
    return wrapper


def bind_tool(fn: Callable[..., Any], svc: ForgeService) -> Callable[..., Any]:
    """Return `fn` with its leading `svc` argument bound, arguments validated, and `svc` hidden."""
    validated = validate_call(fn, config={"arbitrary_types_allowed": True})
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def tool(**kwargs: Any) -> Any:
        return validated(svc, **kwargs)

    return _publish_signature(
        tool,
        signature.replace(parameters=list(signature.parameters.values())[1:]),
        {k: v for k, v in fn.__annotations__.items() if k != "svc"},
    )


def _expose_forge_errors(tool: Callable[..., Any]) -> Callable[..., Any]:
    """Surface FORGE's own error messages; the SDK hides other exception text from clients."""

    @functools.wraps(tool)
    def wrapper(**kwargs: Any) -> Any:
        try:
            return tool(**kwargs)
        except ForgeError as exc:
            raise ToolError(f"[{exc.code}] {exc.message}") from exc

    return _publish_signature(wrapper, inspect.signature(tool), dict(tool.__annotations__))


def build_server(svc: ForgeService) -> MCPServer:
    server = MCPServer(name="forge", instructions=INSTRUCTIONS, version=__version__)
    read_only = {fn.__name__ for fn in READ_ONLY_TOOLS}
    for name, fn in TOOLS.items():
        server.add_tool(
            _expose_forge_errors(bind_tool(fn, svc)),
            name=name,
            description=inspect.getdoc(fn),
            annotations=ToolAnnotations(readOnlyHint=name in read_only, openWorldHint=False),
        )
    return server


def run_stdio(forge_home: Path | None = None) -> None:
    build_server(ForgeService(forge_home=forge_home)).run("stdio")
