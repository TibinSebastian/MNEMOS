#!/usr/bin/env python3
"""MCP server: web search (open-source via ddgs)."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("websearch-mcp")


@mcp.tool()
def web_search(query: str, max_results: int = 5) -> list[dict]:
    """Search the web using DuckDuckGo (open-source). Returns list of {title, href, body}."""
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=min(max(int(max_results), 1), 10)))
        return [{"title": r.get("title"), "href": r.get("href"), "body": r.get("body")} for r in results]
    except Exception as e:
        return [{"error": f"web_search failed: {e}"}]


if __name__ == "__main__":
    mcp.run(transport="stdio")
