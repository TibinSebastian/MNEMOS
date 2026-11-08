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
import os
import re
import sqlite3
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import get_settings

logger = logging.getLogger(__name__)


def _format_ts(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except Exception:
        return str(ts)


def _retrieve_terminal_context(query: str, *, n: int = 6) -> list[dict[str, Any]]:
    """Best-effort semantic retrieval over terminal_commands (ChromaDB)."""
    try:
        from .vector.terminal_store import search_terminal_commands

        return search_terminal_commands(query, n=n)
    except Exception as exc:  # noqa: BLE001 - retrieval is optional; chat must still work
        logger.info("terminal retrieval skipped: %s", exc)
        return []


def _is_actual_git_commit(r: dict[str, Any] | str) -> bool:
    cmd = r if isinstance(r, str) else str((r or {}).get("command") or "")
    c = cmd.lower()
    return "git commit" in c and not c.lstrip().lower().startswith("curl")


def _capture_db_path() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(os.environ.get("CHATAGENT_DB", str(Path(xdg) / "chatAgent/capture.db")))


def _commit_message(cmd: str) -> str | None:
    msg_match = re.search(r'-m\s+(["\'])(.*?)\1', str(cmd or ""))
    return msg_match.group(2) if msg_match else None


def _format_commit_record(top: dict[str, Any], *, intro: str) -> str:
    cmd = str(top.get("command") or "")
    commit_msg = _commit_message(cmd)
    when = _format_ts(top.get("last_ts"))
    where = top.get("git_repo") or top.get("cwd") or "your machine"
    details = [f"you ran it on {when}", f"in `{where}`"]
    if top.get("shell"):
        details.append(f"from `{top.get('shell')}`")
    if (top.get("use_count") or 1) > 1:
        details.append(f"recorded {top.get('use_count')} times")
    detail_text = ", ".join(details)

    parts = [f"{intro} `{cmd}`."]
    if commit_msg:
        parts.append(f'The commit message was "{commit_msg}".')
    parts.append(f"(From your captured terminal history — {detail_text}. I don’t have the Git SHA here because this comes from command history, not a live `git log`.)")
    return " ".join(parts)


def _find_referenced_git_commit(messages: list[dict[str, Any]]) -> str | None:
    # Most recent assistant message first.
    for m in reversed(messages):
        if m.get("role") != "assistant":
            continue
        content = str(m.get("content") or "")
        cmds = re.findall(r"`([^`]*git commit[^`]*)`", content, flags=re.IGNORECASE)
        for cmd in reversed(cmds):
            if _is_actual_git_commit(cmd):
                return cmd
    return None


def _find_commit_record(cmd: str, commits: list[dict[str, Any]]) -> dict[str, Any] | None:
    norm = " ".join(cmd.split())
    for c in commits:
        if str(c.get("command")) == cmd or str(c.get("cmd_norm")) == norm:
            return c
    return None


def _get_git_commits(limit: int = 50) -> list[dict[str, Any]]:
    path = _capture_db_path()
    if not path.exists():
        return []
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(
                "SELECT cmd, cmd_norm, cwd, git_repo, shell, use_count, first_ts, last_ts "
                "FROM terminal_commands WHERE lower(cmd) LIKE '%git commit%' AND lower(cmd) NOT LIKE 'curl%/api/terminal/search%' "
                "ORDER BY last_ts DESC LIMIT ?",
                (limit,),
            ).fetchall()
        except sqlite3.OperationalError as e:
            if "no such table" in str(e).lower():
                return []
            raise
    out = []
    for r in rows:
        d = dict(r)
        d["command"] = d.get("cmd")
        if _is_actual_git_commit(d):
            out.append(d)
    return out


def _resolve_git_commit_followup(query: str, messages: list[dict[str, Any]]) -> str | None:
    q = query.lower().strip()
    commits = _get_git_commits()
    if not commits:
        return None

    ref_cmd = _find_referenced_git_commit(messages)
    ref = _find_commit_record(ref_cmd, commits) if ref_cmd else None

    asks_before = any(
        p in q
        for p in (
            "before that",
            "commit before",
            "message before",
            "one before",
            "previous commit",
            "prior commit",
            "earlier commit",
        )
    ) or (q in {"before that?", "before that", "previous?", "previous", "earlier?", "earlier"} and bool(ref))
    asks_about = any(p in q for p in ("what was it about", "what is it about", "about?", "commit message", "what was the message", "what did i commit"))
    asks_when = any(p in q for p in ("when was", "when did", "what time", "when"))
    asks_command = any(p in q for p in ("what was the command", "which command", "show the command", "exact command", "command"))
    asks_last = any(w in q for w in ("last", "latest", "recent", "most recent", "previous", "what was", "my last"))
    mentions_commit = "commit" in q

    is_git_commit_topic = (
        ("commit" in q and "git" in q)
        or (mentions_commit and asks_last)
        or (mentions_commit and asks_when)
        or (mentions_commit and bool(ref))
        or asks_before
        or (bool(ref) and (asks_about or asks_when or asks_command or q in {"that one?", "that one", "it?"}))
    )

    if asks_before and is_git_commit_topic:
        if ref:
            for i, c in enumerate(commits):
                if c is ref or str(c.get("command")) == str(ref.get("command")):
                    if i + 1 < len(commits):
                        return _format_commit_record(commits[i + 1], intro="Right before that, you ran")
                    return "I can see that commit in your captured terminal history, but I don’t have an earlier `git commit` recorded before it."
        if len(commits) > 1:
            return _format_commit_record(commits[1], intro="The one before your most recent captured commit looks like")

    # Follow-ups about the commit we just discussed.
    if ref and (asks_about or (mentions_commit and "message" in q)):
        msg = _commit_message(str(ref.get("command") or ""))
        when = _format_ts(ref.get("last_ts"))
        if msg:
            return f'It was about "{msg}" — that’s the commit message from `{ref.get("command")}` (captured {when} in `{ref.get("git_repo") or ref.get("cwd")}`).'
        return f"I can see the command `{ref.get('command')}` (captured {when}), but I couldn’t parse a `-m` commit message from it."
    if ref and asks_when and not asks_last and not asks_before and "commit" in (q + " commit"):
        return f"You ran that commit on {_format_ts(ref.get('last_ts'))}: `{ref.get('command')}` (in `{ref.get('git_repo') or ref.get('cwd')}`)."
    if ref and asks_command and not asks_before:
        return _format_commit_record(ref, intro="The command was")

    # Direct "last/recent commit" questions (including "when was my last commit message?").
    wants_last_commit = is_git_commit_topic and (asks_last or asks_when or ("last commit" in q) or ("recent commit" in q))
    if wants_last_commit:
        return _format_commit_record(commits[0], intro="Looks like your last captured commit was")
    if mentions_commit and asks_last:
        return _format_commit_record(commits[0], intro="Looks like your last captured commit was")
    return None


def _grounded_terminal_answer(query: str, results: list[dict[str, Any]], messages: list[dict[str, Any]]) -> str | None:
    # Deterministic handling for git-commit history (including follow-ups like "before that?").
    direct = _resolve_git_commit_followup(query, messages)
    if direct:
        return direct
    return None


async def _build_messages(messages: list[dict[str, Any]], results: list[dict[str, Any]]) -> list[dict[str, str]]:
    base = [{"role": m["role"], "content": m["content"]} for m in messages]
    if not results:
        return base

    lines = [
        "FACTS FROM THE USER'S LOCAL TERMINAL HISTORY (captured on this machine, SQLite/ChromaDB).",
        "These records ARE available to you for this conversation. Use them to answer when relevant.",
        "Do NOT claim you lack access to local files/history/Git/SQLite if the answer is present below.",
        "Do not fabricate commands. If multiple records match, use last_used to identify the most recent.",
        "",
        "Records (sorted by relevance/recency):",
    ]
    for i, r in enumerate(results, start=1):
        repo = f", repo={r.get('git_repo')}" if r.get("git_repo") else ""
        match = f", match={r.get('match')}" if r.get("match") else ""
        lines.append(
            f"{i}. cmd={r.get('command')!r} | last_used={_format_ts(r.get('last_ts'))} | "
            f"use_count={r.get('use_count')} | cwd={r.get('cwd')}{repo} | shell={r.get('shell')}{match}"
        )

    context = "\n".join(lines)
    # Include facts as a user message too (some small models follow it better than system-only).
    augmented = list(base)
    augmented.insert(
        max(len(augmented) - 1, 0),
        {
            "role": "user",
            "content": (
                "Use the following local terminal history facts to answer my next message if relevant.\n\n"
                + context
            ),
        },
    )
    augmented.insert(0, {"role": "system", "content": context})
    return augmented


async def stream_stub_reply(messages: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Stream Ollama chat completion as SSE events."""

    settings = get_settings()
    base = [{"role": m["role"], "content": m["content"]} for m in messages]
    latest_user = next((m["content"] for m in reversed(base) if m.get("role") == "user"), "")
    results = await asyncio.to_thread(_retrieve_terminal_context, latest_user) if latest_user else []

    grounded = _grounded_terminal_answer(latest_user, results, messages)
    if grounded:
        # Deterministic, source-grounded answer for clear history queries (robust with small models).
        yield {"type": "content", "delta": grounded}
        yield {"type": "sources", "sources": []}
        yield {"type": "done"}
        return

    payload = {
        "model": settings.ollama_model,
        "messages": await _build_messages(messages, results),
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
