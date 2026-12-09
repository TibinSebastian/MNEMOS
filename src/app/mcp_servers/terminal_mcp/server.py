#!/usr/bin/env python3
"""MCP server: terminal history (search recent commands) using app.terminal/app.vector."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("terminal-mcp")


@mcp.tool()
def search_terminal_commands(query: str, n: int = 8) -> list[dict]:
    """Search captured terminal commands (SQLite + Chroma) by query."""
    try:
        from app.vector.terminal_store import search_terminal_commands as _search

        return _search(query, n=min(max(int(n), 1), 20))
    except Exception as e:
        return [{"error": str(e)}]


if __name__ == "__main__":
    mcp.run(transport="stdio")
