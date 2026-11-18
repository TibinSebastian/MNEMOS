#!/usr/bin/env python3
"""MCP server: filesystem (read/list/search) scoped to allowed roots (default /opt/chatbot)."""
from __future__ import annotations

import os
from pathlib import Path
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("filesystem-mcp")

DEFAULT_ROOTS = ["/opt/chatbot"]


def _allowed_roots() -> list[Path]:
    raw = os.environ.get("FS_MCP_ROOTS", "").strip()
    if not raw:
        return [Path(r).resolve() for r in DEFAULT_ROOTS]
    return [Path(p.strip()).resolve() for p in raw.split(",") if p.strip()]


def _is_allowed(path: Path) -> bool:
    try:
        rp = path.resolve()
    except Exception:
        return False
    for root in _allowed_roots():
        try:
            rp.relative_to(root)
            return True
        except ValueError:
            continue
    return False


@mcp.tool()
def read_file(path: str, max_chars: int = 20000) -> str:
    """Read a text file if under allowed roots."""
    p = Path(path)
    if not _is_allowed(p):
        return f"Error: path not allowed: {path}"
    if not p.exists() or not p.is_file():
        return f"Error: file not found: {path}"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > max_chars:
            return text[:max_chars] + "\n...[truncated]"
        return text
    except Exception as e:
        return f"Error reading file: {e}"


@mcp.tool()
def list_dir(path: str) -> list[str]:
    """List directory entries if under allowed roots."""
    p = Path(path)
    if not _is_allowed(p):
        return [f"Error: path not allowed: {path}"]
    if not p.exists() or not p.is_dir():
        return [f"Error: dir not found: {path}"]
    try:
        return sorted([x.name + ("/" if x.is_dir() else "") for x in p.iterdir()])[:200]
    except Exception as e:
        return [f"Error: {e}"]


if __name__ == "__main__":
    mcp.run(transport="stdio")
