"""LLM-inferred intent (no fixed list)."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict

from app.llm.gateway import generate_text

logger = logging.getLogger(__name__)

INTENT_PROMPT = """You infer the user's intent for a coding/assistant chat.
Return ONLY a single JSON object (no markdown) with keys:
- "intent": a short snake_case label you choose (e.g. terminal_history_lookup, web_search, filesystem_help, code_question, smalltalk, general_question). Do NOT use a fixed predefined list; pick what fits best.
- "reason": one short sentence.

User message:
{message}
"""


def infer_intent(user_message: str, history: list[Dict[str, Any]] | None = None) -> tuple[str, str]:
    """Return (intent, reason). Falls back to ('unknown','') on failure."""
    msg = (user_message or "").strip()
    if not msg:
        return "unknown", ""
    prompt = INTENT_PROMPT.format(message=msg)
    try:
        raw = generate_text(system_prompt="You are an intent classifier. Output only JSON.", user_message=prompt, history=None)
        raw = (raw or "").strip()
        # strip code fences if any
        if raw.startswith("```"):
            raw = raw.split("```", 2)[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
        intent = str(data.get("intent") or "unknown").strip().lower().replace(" ", "_")[:80] or "unknown"
        reason = str(data.get("reason") or "").strip()[:240]
        return intent, reason
    except Exception as e:
        logger.warning("intent inference failed: %s", e)
        return "unknown", ""