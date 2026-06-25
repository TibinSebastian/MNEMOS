"""POST /api/chat — streaming SSE endpoint.

Accepts a conversation history and streams a synthesized answer back to
the client using Server-Sent Events. The wire format is the contract
documented in frontend/app.js -> handleStreamEvent:

  data: {"type": "content",  "delta": "..."}\n\n
  data: {"type": "sources",  "sources": [...]}\n\n
  data: {"type": "done"}\n\n
  data: {"type": "error",   "message": "..."}\n\n
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .stub import stream_stub_reply

logger = logging.getLogger(__name__)

router = APIRouter()


class ChatMessage(BaseModel):
    """A single turn in the conversation history."""

    role: str = Field(..., description="Either 'user' or 'assistant'.")
    content: str = Field(..., description="Message text.")


class ChatRequest(BaseModel):
    """Body for POST /api/chat."""

    messages: list[ChatMessage] = Field(
        ...,
        description="Full conversation history, oldest first.",
        min_length=1,
    )


def _format_sse(event: dict[str, Any]) -> str:
    """Format a single SSE event.

    Per the SSE spec, the payload is a single line prefixed with "data: "
    and terminated by a blank line. The frontend parser splits on
    "\\n\\n" and reads each "data:" line independently.
    """

    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


async def _event_stream(messages: list[ChatMessage]) -> AsyncIterator[str]:
    """Yield SSE-formatted strings, including a final error event on failure.

    Wrapping the stub generator in a try/except means a failure during
    streaming produces a visible "error" event rather than silently
    closing the connection, which the frontend renders inline on the
    assistant message.
    """

    try:
        async for event in stream_stub_reply(
            [m.model_dump() for m in messages]
        ):
            yield _format_sse(event)
    except Exception as exc:  # noqa: BLE001 — surface any stub failure to client
        logger.exception("chat stream failed")
        yield _format_sse({"type": "error", "message": str(exc) or exc.__class__.__name__})


@router.post("/api/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    """Stream a synthesized answer for the given conversation."""

    if request.messages[-1].role != "user":
        # The last message must come from the user: a request ending in
        # an assistant turn has no question to answer.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The last message in `messages` must have role='user'.",
        )

    return StreamingResponse(
        _event_stream(request.messages),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable proxy buffering, if any
        },
    )
