"""LLM backend: streams chat completions from a local Ollama server.

Keeps the original `stream_stub_reply` name so routes_chat.py is untouched.
Event vocabulary (must match frontend/app.js -> handleStreamEvent):

  {"type": "content",  "delta": "..."}
  {"type": "sources",  "sources": [...]}
  {"type": "done"}
  {"type": "error",   "message": "..."}
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from .config import get_settings

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

DEFAULT_SYSTEM_PROMPT = (
    "You are mrChatAGent, a local conversational assistant. "
    "Answer clearly and helpfully. When terminal history facts are provided, use only those facts for claims about the user's past commands; "
    "cite cmd and last_used, and do not invent commands, timestamps, paths, or Git SHAs."
)

DEFAULT_RAG_CONTEXT = (
    "## Terminal history facts\n"
    "Source: captured local terminal commands (SQLite/ChromaDB). Use only relevant facts.\n"
    "{facts}"
)


@lru_cache(maxsize=8)
def _load_prompt(name: str, default: str) -> str:
    try:
        path = PROMPTS_DIR / name
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
    except Exception as exc:  # noqa: BLE001
        logger.info("prompt load failed for %s: %s", name, exc)
    return default


def _format_ts(ts: Any) -> str:
    try:
        return (
            datetime.fromtimestamp(float(ts), tz=timezone.utc)
            .astimezone()
            .strftime("%Y-%m-%d %H:%M:%S %Z")
        )
    except Exception:
        return str(ts)


def _retrieve_terminal_context(query: str, *, n: int = 8) -> list[dict[str, Any]]:
    """Best-effort semantic/structured retrieval over terminal_commands."""
    try:
        from .vector.terminal_store import search_terminal_commands

        return search_terminal_commands(query, n=n)
    except Exception as exc:  # noqa: BLE001 - retrieval is optional; chat must still work
        logger.info("terminal retrieval skipped: %s", exc)
        return []


def _build_retrieval_query(messages: list[dict[str, str]]) -> str:
    """Generic query builder (no intent-specific hardcoded answers)."""
    latest_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
    latest_user = (latest_user or "").strip()
    if not latest_user:
        return ""
    # For short/vague follow-ups, include recent user context to improve retrieval.
    if len(latest_user.split()) <= 5:
        prior_users = [m["content"].strip() for m in messages if m.get("role") == "user" and m.get("content")]
        if len(prior_users) >= 2:
            context = " ".join(prior_users[-3:-1])
            return f"{context}\nFollow-up: {latest_user}".strip()
    return latest_user


def _format_facts(results: list[dict[str, Any]]) -> str:
    if not results:
        return "(no matching terminal history facts retrieved)"
    lines = []
    for i, r in enumerate(results, start=1):
        cmd = r.get("command") or r.get("cmd") or ""
        repo = r.get("git_repo") or ""
        cwd = r.get("cwd") or ""
        where = f"repo={repo}" if repo else f"cwd={cwd}"
        match = r.get("match")
        match_note = f", match={match}" if match else ""
        lines.append(
            f"{i}. cmd: `{cmd}`\n"
            f"   last_used: {_format_ts(r.get('last_ts'))} (use for most recent/latest)\n"
            f"   use_count: {r.get('use_count')} | {where} | shell: {r.get('shell')}{match_note}"
        )
    return "\n".join(lines)


def _build_messages(
    messages: list[dict[str, Any]], results: list[dict[str, Any]]
) -> list[dict[str, str]]:
    base = [{"role": m["role"], "content": m["content"]} for m in messages]
    system = _load_prompt("system.md", DEFAULT_SYSTEM_PROMPT)
    out: list[dict[str, str]] = [{"role": "system", "content": system}]

    if results:
        rag_template = _load_prompt("rag_context.md", DEFAULT_RAG_CONTEXT)
        facts = _format_facts(results)
        if "{facts}" in rag_template:
            rag_block = rag_template.replace("{facts}", facts)
        else:
            rag_block = rag_template.rstrip() + "\n\n" + facts
        # Provide facts as a dedicated context message (prompt-file driven, no hardcoded answers).
        out.append({"role": "system", "content": rag_block})

    out.extend(base)
    return out


async def stream_stub_reply(messages: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Stream Ollama chat completion as SSE events."""

    settings = get_settings()
    base = [{"role": m["role"], "content": m["content"]} for m in messages]
    query = _build_retrieval_query(base)
    results = await asyncio.to_thread(_retrieve_terminal_context, query) if query else []

    payload = {
        "model": settings.ollama_model,
        "messages": _build_messages(messages, results),
        "stream": True,
    }

    async with httpx.AsyncClient(timeout=None) as client:
        async with client.stream(
            "POST", f"{settings.ollama_url}/api/chat", json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                delta = chunk.get("message", {}).get("content", "")
                if delta:
                    yield {"type": "content", "delta": delta}
                if chunk.get("done"):
                    break

    yield {"type": "sources", "sources": []}
    yield {"type": "done"}
