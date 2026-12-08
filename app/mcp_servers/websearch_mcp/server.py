#!/usr/bin/env python3
"""MCP server: web search (open-source via ddgs)."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app.capabilities.websearch import web_search as _web_search

mcp = FastMCP("websearch-mcp")


@mcp.tool()
def web_search(query: str, max_results: int = 5) -> list[dict]:
    """Search the web using DuckDuckGo (open-source). Returns list of {title, href, body}."""
    return _web_search(query, max_results)


if __name__ == "__main__":
    mcp.run(transport="stdio")
