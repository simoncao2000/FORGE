"""`python -m forge_core.mcp` starts the stdio MCP server against FORGE_HOME."""

from forge_core.mcp.server import run_stdio

if __name__ == "__main__":
    run_stdio()
