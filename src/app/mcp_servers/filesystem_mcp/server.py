#!/usr/bin/env python3
"""MCP server: filesystem (read/list) scoped to allowed roots (default /opt/chatbot)."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app.capabilities.filesystem import list_dir as _list_dir
from app.capabilities.filesystem import read_file as _read_file

mcp = FastMCP("filesystem-mcp")


@mcp.tool()
def read_file(path: str, max_chars: int = 20000) -> str:
    """Read a text file if under allowed roots."""
    return _read_file(path, max_chars)


@mcp.tool()
def list_dir(path: str) -> list[str]:
    """List directory entries if under allowed roots."""
    return _list_dir(path)


if __name__ == "__main__":
    mcp.run(transport="stdio")
