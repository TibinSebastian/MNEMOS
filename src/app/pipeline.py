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
from app.config.settings import settings
from app.memory import episodic
from app.memory import retrieval as memory_retrieval
from app.memory import synthesis as memory_synthesis
from app.memory.db import require_scope
from app.services.chat_service import chat_service
from app.services.intent_service import infer_intent

logger = logging.getLogger(__name__)


def _retrieve_memory_context(
    query: str,
    *,
    tenant: str,
    namespace: str,
    turn_id: str,
) -> dict[str, Any]:
    """Local in-process memory recall (no MCP). Returns structured evidence."""
    try:
        return memory_retrieval.build_context(
            query,
            tenant=tenant,
            namespace=namespace,
            k=settings.memory.recall_k,
            max_chars=settings.memory.context_max_chars,
            kinds=("episodic", "semantic", "procedural"),
            exclude_turn_id=turn_id,
        )
    except Exception as e:
        logger.exception("local memory retrieval failed")
        return {"context": "", "citations": [], "used_ids": [], "count": 0, "items": [], "error": str(e)}


def _format_memory_context(ctx: dict[str, Any]) -> str:
    if ctx.get("error"):
        return f"### Retrieved memories (local)\n(unavailable: {ctx['error']})"
    if not ctx.get("context"):
        return ""
    return "### Retrieved memories (local)\n" + ctx["context"]


async def retrieve_context(
    user_message: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Infer intent, then fetch local memory + MCP context."""
    tenant, namespace = require_scope(tenant, namespace)
    if not (session_id or "").strip():
        raise ValueError("session_id is required")
    if not (turn_id or "").strip():
        raise ValueError("turn_id is required")
    query = (user_message or "").strip()
    if not query or query.startswith("System:"):
        return ""

    parts: list[str] = []
    memory_ctx = await asyncio.to_thread(
        _retrieve_memory_context, query, tenant=tenant, namespace=namespace, turn_id=turn_id
    )
    memory_context = _format_memory_context(memory_ctx)
    if memory_context:
        parts.append(memory_context)

    try:
        intent, reason = await asyncio.to_thread(infer_intent, query, history)
        logger.info("Detected intent: %s (%s)", intent, reason)
    except Exception:
        logger.exception("intent detection failed")
        intent = "unknown"

    try:
        mcp_context = await retrieve_context_via_mcp(
            query, tenant=tenant, namespace=namespace, intent=intent
        )
    except Exception as e:
        logger.exception("MCP retrieval failed")
        mcp_context = f"(MCP retrieval error: {e})"
    if mcp_context:
        parts.append(mcp_context)
    return "\n\n".join(parts).strip()


async def stream_turn(
    user_message: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> AsyncIterator[str]:
    """Stream the assistant reply for a single turn."""
    tenant, namespace = require_scope(tenant, namespace)
    history = history or []
    context = await retrieve_context(
        user_message,
        tenant=tenant,
        namespace=namespace,
        session_id=session_id,
        turn_id=turn_id,
        history=history,
    )
    parts: list[str] = []
    try:
        async for delta in chat_service.stream_reply(
            user_input=user_message,
            history=history,
            extra_context=context,
        ):
            parts.append(delta)
            yield delta
    except (GeneratorExit, asyncio.CancelledError):
        raise
    except Exception:
        raise
    else:
        reply = "".join(parts)
        if settings.memory.enabled and reply.strip() and not (user_message or "").startswith("System:"):
            try:
                episodic.commit_turn(
                    tenant=tenant,
                    namespace=namespace,
                    session_id=session_id,
                    turn_id=turn_id,
                    user_text=user_message,
                    assistant_text=reply,
                )
            except Exception:
                logger.exception("episodic commit failed (stream)")


async def run_turn(
    user_message: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Generate the full assistant reply for a single turn."""
    tenant, namespace = require_scope(tenant, namespace)
    if (user_message or "").startswith("System:"):
        return ""
    history = history or []
    context = await retrieve_context(
        user_message,
        tenant=tenant,
        namespace=namespace,
        session_id=session_id,
        turn_id=turn_id,
        history=history,
    )
    reply = await asyncio.to_thread(
        chat_service.generate_reply,
        user_input=user_message,
        history=history,
        extra_context=context,
    )
    if settings.memory.enabled and reply and reply.strip():
        try:
            episodic.commit_turn(
                tenant=tenant,
                namespace=namespace,
                session_id=session_id,
                turn_id=turn_id,
                user_text=user_message,
                assistant_text=reply,
            )
        except Exception:
            logger.exception("episodic commit failed")
    return reply
