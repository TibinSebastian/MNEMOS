"""MCP client helpers (stdio). Calls configured MCP servers/tools."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


def _mcp_servers_config() -> List[Dict[str, Any]]:
    # Default: run the 3 local stdio servers
    return [
        {
            "name": "terminal",
            "transport": "stdio",
            "command": "python3",
            "args": ["-m", "app.mcp_servers.terminal_mcp.server"],
        },
        {
            "name": "filesystem",
            "transport": "stdio",
            "command": "python3",
            "args": ["-m", "app.mcp_servers.filesystem_mcp.server"],
        },
        {
            "name": "websearch",
            "transport": "stdio",
            "command": "python3",
            "args": ["-m", "app.mcp_servers.websearch_mcp.server"],
        },
    ]


async def call_mcp_tool(server_name: str, tool_name: str, arguments: Dict[str, Any]) -> Any:
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except Exception as e:
        return {"error": f"mcp not available: {e}"}

    cfg = next((s for s in _mcp_servers_config() if s["name"] == server_name), None)
    if not cfg:
        return {"error": f"unknown server: {server_name}"}
    if cfg.get("transport") != "stdio":
        return {"error": f"unsupported transport: {cfg.get('transport')}"}

    params = StdioServerParameters(
        command=cfg["command"],
        args=cfg.get("args", []),
        env=cfg.get("env"),
    )
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments=arguments)
                # result.content is list of content blocks
                out = []
                for c in (result.content or []):
                    if hasattr(c, "text"):
                        out.append(c.text)
                    else:
                        out.append(str(c))
                # Try to parse JSON if looks like JSON
                joined = "\n".join(out)
                try:
                    return json.loads(joined)
                except Exception:
                    return joined
    except Exception as e:
        logger.exception("mcp call failed")
        return {"error": str(e)}


async def retrieve_context_via_mcp(user_query: str, intent: str = "unknown") -> str:
    """Call MCP servers to gather context and return a formatted string (intent-aware)."""
    parts: List[str] = []
    intent_l = (intent or "unknown").lower()

    want_terminal = any(k in intent_l for k in ["terminal", "command", "shell", "history", "git", "bash", "zsh"])
    want_web = any(k in intent_l for k in ["web", "search", "news", "latest", "online", "browse"])
    want_fs = any(k in intent_l for k in ["file", "filesystem", "read", "codebase", "repo", "folder"])

    # default: if nothing matches, do both terminal + web (current behavior)
    if not (want_terminal or want_web or want_fs):
        want_terminal = True
        want_web = True

    if want_terminal:
        term = await call_mcp_tool("terminal", "search_terminal_commands", {"query": user_query, "n": 6})
        if isinstance(term, list) and term and not (isinstance(term[0], dict) and "error" in term[0]):
            parts.append("### Terminal history (from MCP: terminal)\n" + json.dumps(term, indent=2, ensure_ascii=False))
        elif isinstance(term, dict) and term.get("error"):
            parts.append(f"### Terminal history\n(unavailable: {term.get('error')})")
        elif isinstance(term, str):
            parts.append("### Terminal history\n" + term)

    if want_web:
        web = await call_mcp_tool("websearch", "web_search", {"query": user_query, "max_results": 5})
        if isinstance(web, list) and web and not (isinstance(web[0], dict) and "error" in web[0]):
            parts.append("### Web search (from MCP: websearch)\n" + json.dumps(web, indent=2, ensure_ascii=False))
        elif isinstance(web, dict) and web.get("error"):
            parts.append(f"### Web search\n(unavailable: {web.get('error')})")
        elif isinstance(web, str):
            parts.append("### Web search\n" + web)

    if want_fs:
        parts.append("### Filesystem\n(filesystem MCP available; no automatic path-based fetch yet)")

    return "\n\n".join(parts).strip()
