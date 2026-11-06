"""LLM backend: streams chat completions from a local Ollama server.

Keeps the original `stream_stub_reply` name so routes_chat.py is untouched.
Event vocabulary (must match frontend/app.js -> handleStreamEvent):

  {"type": "content",  "delta": "..."}
  {"type": "sources",  "sources": [...]}
  {"type": "done"}
  {"type": "error",   "message": "..."}
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import get_settings


async def stream_stub_reply(messages: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Stream Ollama chat completion as SSE events."""

    settings = get_settings()
    payload = {
        "model": settings.ollama_model,
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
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
