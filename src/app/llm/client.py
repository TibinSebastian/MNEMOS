"""Compatibility wrapper over the provider-agnostic LLM gateway.

Kept so existing callers (`get_llm_client().invoke(...)`) keep working without
LangChain. New code should call `app.llm.gateway` directly.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.config.settings import settings
from app.llm.gateway import generate_text

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, temperature: Optional[float] = None):
        self.temperature = settings.llm.temperature if temperature is None else float(temperature)

    def bind_tools(self, tools: List[Any]) -> "LLMClient":
        raise NotImplementedError(
            "Tool binding is provider-specific; use the MCP layer instead of LangChain tool binding."
        )

    def invoke(
        self,
        system_prompt: str,
        user_message: str,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        return generate_text(
            system_prompt=system_prompt,
            user_message=user_message,
            history=history,
            temperature=self.temperature,
        )


def get_llm_client(temperature: Optional[float] = None) -> LLMClient:
    return LLMClient(temperature=temperature)
