"""
API Routes (SSE streaming)
"""
from datetime import datetime
import json
import logging
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.schemas import (
    ChatRequest, ChatResponse, HealthResponse, LanguageChangeRequest,
    SessionInfo, SessionDeleteResponse, SessionListResponse
)
from app.config.settings import settings
from app.services.session_service import session_manager
from app.redis_services.message_history_store import message_history_store
from app.mcp_client import retrieve_context_via_mcp
from app.services.chat_service import chat_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chatbot", tags=["Chat API"])


async def _get_or_create_chat_session(request: ChatRequest, req: Request):
    session_id = request.session_id
    tenant = req.headers.get("X-Tenant", settings.app.default_tenant)
    logger.info(f"Request received with session_id: {session_id}, tenant: {tenant}")
    session = None

    if session_id:
        session = await session_manager.get_session(session_id, tenant=tenant)
        if session:
            logger.info(f"Found existing session with id: {session_id}")

    if not session:
        logger.info("Creating new session.")
        session_id, session = await session_manager.create_session(session_id=session_id, tenant=tenant)
        logger.info(f"Created new session: {session_id}")

    return session_id, session


@router.get("/", response_model=HealthResponse)
async def health_check():
    return HealthResponse(
        status="healthy",
        timestamp=datetime.utcnow().isoformat(),
        services={"api": True, "orchestration_layer": True, "data_layer": True}
    )


def _format_sse(event: dict[str, Any]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


async def _sse_event_stream(session_id: str, tenant: str, user_message: str) -> AsyncIterator[str]:
    try:
        yield _format_sse({"type": "session", "session_id": session_id})
        turns = message_history_store.get_messages(session_id, tenant, 20)
        history = []
        for turn in turns:
            content = turn.get("text") or turn.get("message") or ""
            if content:
                history.append({"role": turn.get("role"), "message": content})

        try:
            ctx = await retrieve_context_via_mcp(user_message)
        except Exception as e:
            logger.exception("MCP retrieval failed")
            ctx = f"(MCP retrieval error: {e})"

        full_reply = ""
        async for delta in chat_service.stream_reply(
            user_input=user_message,
            history=history,
            extra_context=ctx or "",
        ):
            full_reply += delta
            yield _format_sse({"type": "content", "delta": delta})

        message_history_store.add_message(session_id, tenant, "user", user_message, lang="en")
        if full_reply:
            message_history_store.add_message(session_id, tenant, "assistant", full_reply, lang="en")

        yield _format_sse({"type": "done"})
    except Exception as e:
        logger.exception("stream failed")
        yield _format_sse({"type": "error", "message": str(e) or e.__class__.__name__})


@router.post("/chat")
async def chat_endpoint(request: ChatRequest, req: Request):
    """SSE streaming chat endpoint."""
    session_id, session = await _get_or_create_chat_session(request, req)
    tenant = session.state.session_state.tenant
    user_message = request.message

    return StreamingResponse(
        _sse_event_stream(session_id, tenant, user_message),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )





@router.get("/history/{session_id}")
async def get_chat_history(session_id: str, req: Request):
    tenant = req.headers.get("X-Tenant", settings.app.default_tenant)
    session = await session_manager.get_session(session_id, tenant=tenant)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return message_history_store.get_messages(session_id, tenant, 20)


@router.delete("/session/{session_id}", response_model=SessionDeleteResponse)
async def delete_session_endpoint(session_id: str):
    if await session_manager.delete_session(session_id):
        return SessionDeleteResponse(message="Session deleted successfully", session_id=session_id)
    raise HTTPException(status_code=404, detail="Session not found")


@router.get("/session/{session_id}", response_model=SessionInfo)
async def get_session_status(session_id: str):
    info = await session_manager.get_session_info(session_id)
    if info:
        return SessionInfo(**info)
    raise HTTPException(status_code=404, detail="Session not found")


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions():
    sessions = []
    for sid in session_manager.sessions.keys():
        info = await session_manager.get_session_info(sid)
        if info:
            sessions.append(SessionInfo(**info))
    return SessionListResponse(total_sessions=len(sessions), sessions=sessions)
