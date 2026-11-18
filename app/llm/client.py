import logging
from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from typing import List, Dict, Any
from app.config.settings import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """Wrapper for OpenAI LLM client with Tool Calling support"""

    def __init__(self, temperature: float = None):
        """
        Initialize LLM client

        Args:
            temperature: Optional override for default temperature
        """

        self.temperature = temperature if temperature is not None else settings.llm.temperature
        self.model = settings.llm.model

        self._client = None

    @property
    def client(self) -> ChatOpenAI:
        """Get or create the ChatOpenAI client"""
        if self._client is None:
            self._client = ChatOpenAI(
                model=self.model,
                temperature=self.temperature,
                api_key=settings.openai_api_key,
                timeout=30
            )
        return self._client

    def bind_tools(self, tools: List[Any]) -> Any:
        """Bind tools to the model for native tool calling"""
        logger.info(f"Binding {len(tools)} tools to LLM")
        return self.client.bind_tools(tools)

    def invoke(self, system_prompt: str, user_message: str, history: List[Dict[str, Any]] = None) -> str:
        """
        Invoke the LLM with a system prompt and user message (Text-only fallback)
        """
        logger.info("Invoking LLM...")
        # No scrubbing: use text as-is
        messages = [SystemMessage(content=system_prompt or "")]

        if history:
            for message in history:
                if isinstance(message, dict):
                    role = message.get("role")
                    content = message.get("message") or message.get("content") or message.get("text") or ""

                    if role == "user" and content:
                        messages.append(HumanMessage(content=content))
                    elif (role == "agent" or role == "assistant") and content:
                        messages.append(AIMessage(content=content))
                elif isinstance(message, (HumanMessage, AIMessage)):
                    # Add existing message objects as-is
                    messages.append(message)

        # Use current user message as-is
        messages.append(HumanMessage(content=user_message or ""))

        response = self.client.invoke(messages)
        logger.info("LLM response received successfully")
        return response.content.strip()


def get_llm_client(temperature: float = None) -> LLMClient:
    """
    Factory function to get LLM client
    """
    return LLMClient(temperature=temperature)
