"""Web search capability (open-source via ddgs).

Reused by the `websearch-mcp` server and the federating `mnemos-mcp` server so the
logic lives in exactly one place.
"""
from __future__ import annotations


def web_search(query: str, max_results: int = 5) -> list[dict]:
    """Search the web using DuckDuckGo. Returns list of {title, href, body}."""
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=min(max(int(max_results), 1), 10)))
        return [
            {"title": r.get("title"), "href": r.get("href"), "body": r.get("body")}
            for r in results
        ]
    except Exception as e:
        return [{"error": f"web_search failed: {e}"}]
