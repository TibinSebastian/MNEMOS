"""Turn pipeline: the plain-async replacement for the former LangGraph graph.

A single user turn is a linear sequence:
    intent detection -> MCP context retrieval -> response generation.

Both the streaming (`stream_turn`) and non-streaming (`run_turn`) entry points
share the same `retrieve_context` step. Blocking helpers (intent inference and
non-streaming generation) are offloaded to a worker thread so the event loop
stays responsive.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from app.mcp_client import retrieve_context_via_mcp
from app.services.chat_service import chat_service
from app.services.intent_service import infer_intent

logger = logging.getLogger(__name__)


async def retrieve_context(
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Infer intent, then fetch intent-aware context via MCP."""
    query = (user_message or "").strip()
    if not query or query.startswith("System:"):
        return ""
    try:
        intent, reason = await asyncio.to_thread(infer_intent, query, history)
        logger.info("Detected intent: %s (%s)", intent, reason)
        return await retrieve_context_via_mcp(query, intent=intent) or ""
    except Exception as e:
        logger.exception("MCP retrieval failed")
        return f"(MCP retrieval error: {e})"


async def stream_turn(
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
) -> AsyncIterator[str]:
    """Stream the assistant reply for a single turn."""
    history = history or []
    context = await retrieve_context(user_message, history)
    async for delta in chat_service.stream_reply(
        user_input=user_message,
        history=history,
        extra_context=context,
    ):
        yield delta


async def run_turn(
    user_message: str,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Generate the full assistant reply for a single turn."""
    if (user_message or "").startswith("System:"):
        return ""
    history = history or []
    context = await retrieve_context(user_message, history)
    return await asyncio.to_thread(
        chat_service.generate_reply,
        user_input=user_message,
        history=history,
        extra_context=context,
    )
