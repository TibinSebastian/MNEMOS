import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from app.llm.gateway import generate_text, stream_text
from app.llm.prompts import CHAT_SYSTEM_PROMPT

logger = logging.getLogger(__name__)


class ChatService:
    """Business logic for generating conversational replies."""

    def _build_system_prompt(self, extra_context: str = "") -> str:
        system_prompt = CHAT_SYSTEM_PROMPT
        if extra_context and extra_context.strip():
            system_prompt = system_prompt + "\n\n## Retrieved context (from MCP/tools)\n" + extra_context.strip()
        return system_prompt

    def generate_reply(
        self,
        user_input: str,
        history: Optional[List[Dict[str, Any]]] = None,
        extra_context: str = "",
    ) -> str:
        system_prompt = self._build_system_prompt(extra_context)
        return generate_text(system_prompt=system_prompt, user_message=user_input, history=history or [])

    async def stream_reply(
        self,
        user_input: str,
        history: Optional[List[Dict[str, Any]]] = None,
        extra_context: str = "",
    ) -> AsyncIterator[str]:
        system_prompt = self._build_system_prompt(extra_context)
        async for delta in stream_text(system_prompt=system_prompt, user_message=user_input, history=history or []):
            yield delta


# Global instance
chat_service = ChatService()
