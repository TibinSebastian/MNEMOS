"""
API Routes (SSE streaming)
"""
from datetime import datetime
import json
import logging
import uuid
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
from app.pipeline import stream_turn
from app.infra.health import health_report

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chatbot", tags=["Chat API"])


def _request_scope(req: Request) -> tuple[str, str]:
    # Single-user default: tenant/namespace come from headers/config.
    # Multi-user deployments must derive tenant from authenticated identity, not X-Tenant.
    tenant = (req.headers.get("X-Tenant") or settings.app.default_tenant).strip()
    namespace = (req.headers.get("X-Namespace") or settings.app.default_namespace).strip()
    if not tenant:
        raise HTTPException(status_code=400, detail="tenant is required")
    if not namespace:
        raise HTTPException(status_code=400, detail="namespace is required")
    return tenant, namespace


def _turn_id(request: ChatRequest) -> str:
    turn_id = (request.turn_id or "").strip()
    return turn_id or str(uuid.uuid4())


async def _get_or_create_chat_session(request: ChatRequest, req: Request):
    session_id = request.session_id
    tenant, namespace = _request_scope(req)
    logger.info(f"Request received with session_id: {session_id}, tenant: {tenant}, namespace: {namespace}")
    session = None

    if session_id:
        session = await session_manager.get_session(session_id, tenant=tenant, namespace=namespace)
        if session and (session.tenant != tenant or session.namespace != namespace):
            raise HTTPException(status_code=403, detail="session scope mismatch")
        if session:
            logger.info(f"Found existing session with id: {session_id}")

    if not session:
        logger.info("Creating new session.")
        session_id, session = await session_manager.create_session(
            session_id=session_id, tenant=tenant, namespace=namespace
        )
        logger.info(f"Created new session: {session_id}")

    return session_id, session, tenant, namespace


@router.get("/", response_model=HealthResponse)
async def health_check(mode: str = "readiness"):
    report = health_report(mode=mode)
    # Preserve existing service keys for compatibility while exposing real checks.
    services = dict(report.get("services") or {})
    services.setdefault("api", True)
    services.setdefault("orchestration_layer", bool(services.get("ollama") or services.get("openai") or False))
    services.setdefault("data_layer", bool(services.get("sqlite") and services.get("chroma")))
    return HealthResponse(
        status=report["status"],
        timestamp=report["timestamp"],
        services=services,
        mode=report.get("mode", "readiness"),
        checks=report.get("checks", []),
    )


def _format_sse(event: dict[str, Any]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


async def _sse_event_stream(
    session_id: str,
    tenant: str,
    namespace: str,
    turn_id: str,
    user_message: str,
) -> AsyncIterator[str]:
    try:
        yield _format_sse({"type": "session", "session_id": session_id, "turn_id": turn_id})
        turns = message_history_store.get_messages(session_id, tenant, namespace, 20)
        history = []
        for turn in turns:
            content = turn.get("text") or turn.get("message") or ""
            if content:
                history.append({"role": turn.get("role"), "message": content})

        full_reply = ""
        async for delta in stream_turn(
            user_message,
            tenant=tenant,
            namespace=namespace,
            session_id=session_id,
            turn_id=turn_id,
            history=history,
        ):
            full_reply += delta
            yield _format_sse({"type": "content", "delta": delta})

        message_history_store.add_message(session_id, tenant, namespace, "user", user_message, lang="en")
        if full_reply:
            message_history_store.add_message(session_id, tenant, namespace, "assistant", full_reply, lang="en")

        yield _format_sse({"type": "done"})
    except Exception as e:
        logger.exception("stream failed")
        yield _format_sse({"type": "error", "message": str(e) or e.__class__.__name__})


@router.post("/chat")
async def chat_endpoint(request: ChatRequest, req: Request):
    """SSE streaming chat endpoint."""
    session_id, _session, tenant, namespace = await _get_or_create_chat_session(request, req)
    turn_id = _turn_id(request)

    return StreamingResponse(
        _sse_event_stream(session_id, tenant, namespace, turn_id, request.message),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )





@router.get("/history/{session_id}")
async def get_chat_history(session_id: str, req: Request):
    tenant, namespace = _request_scope(req)
    session = await session_manager.get_session(session_id, tenant=tenant, namespace=namespace)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return message_history_store.get_messages(session_id, tenant, namespace, 20)


@router.delete("/session/{session_id}", response_model=SessionDeleteResponse)
async def delete_session_endpoint(session_id: str, req: Request):
    tenant, namespace = _request_scope(req)
    if await session_manager.delete_session(session_id, tenant=tenant, namespace=namespace):
        return SessionDeleteResponse(message="Session deleted successfully", session_id=session_id)
    raise HTTPException(status_code=404, detail="Session not found")


@router.get("/session/{session_id}", response_model=SessionInfo)
async def get_session_status(session_id: str, req: Request):
    tenant, namespace = _request_scope(req)
    info = await session_manager.get_session_info(session_id, tenant=tenant, namespace=namespace)
    if info:
        return SessionInfo(**info)
    raise HTTPException(status_code=404, detail="Session not found")


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(req: Request):
    tenant, namespace = _request_scope(req)
    sessions = []
    for key in list(session_manager.sessions.keys()):
        key_tenant, key_namespace, sid = key
        if key_tenant != tenant or key_namespace != namespace:
            continue
        info = await session_manager.get_session_info(sid, tenant=tenant, namespace=namespace)
        if info:
            sessions.append(SessionInfo(**info))
    return SessionListResponse(total_sessions=len(sessions), sessions=sessions)
