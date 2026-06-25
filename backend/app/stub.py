"""Stub LLM + search.

This module is the single swap point between the current placeholder
behaviour and the real implementation. Replace `stream_stub_reply` with a
function that calls an LLM provider and a web search service while keeping
the same event vocabulary and async generator interface.

Event vocabulary (must match frontend/app.js -> handleStreamEvent):

  {"type": "content",  "delta": "..."}      one or more, in order
  {"type": "sources",  "sources": [{"url": "...", "title": "..."}]}
  {"type": "done"}                           final event on success
  {"type": "error",   "message": "..."}     final event on failure
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any


# Hardcoded sources for the stub. Real implementation will collect these
# from the web search provider.
_STUB_SOURCES: list[dict[str, str]] = [
    {
        "url": "https://example.com/stub-source-1",
        "title": "Stub source 1 (replace with real search results)",
    },
    {
        "url": "https://example.com/stub-source-2",
        "title": "Stub source 2 (replace with real search results)",
    },
]


def _build_reply(user_text: str) -> str:
    """Return a short, coherent stub reply that references the user's text.

    The reply is intentionally generic so the UI can be exercised
    end-to-end without any real LLM call.
    """

    user_text = user_text.strip()
    if not user_text:
        user_text = "your question"

    return (
        "This is a stub response from mrChatAgent.\n\n"
        "You asked: \"" + user_text + "\".\n\n"
        "The real backend will search the web for relevant sources, "
        "synthesize an answer, and stream it back token by token. "
        "Sources used will be listed below the reply."
    )


def _split_into_chunks(text: str, chunk_size: int = 24) -> list[str]:
    """Split a string into small chunks for visible streaming.

    The chunks are word-aligned so we never break mid-word.
    """

    words = text.split(" ")
    chunks: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current + " ")
            current = word
    if current:
        chunks.append(current)
    return chunks


async def stream_stub_reply(messages: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Yield SSE events representing a stub answer.

    Args:
        messages: The full conversation history from the request. The most
            recent user message is used to seed the canned reply.

    Yields:
        Dicts in the event vocabulary described at the top of this module.
    """

    last_user_text = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_text = str(m.get("content", ""))
            break

    reply = _build_reply(last_user_text)

    for chunk in _split_into_chunks(reply):
        yield {"type": "content", "delta": chunk}
        # Small sleep makes the streaming animation visible in the UI.
        await asyncio.sleep(0.05)

    yield {"type": "sources", "sources": list(_STUB_SOURCES)}
    yield {"type": "done"}
