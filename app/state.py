from pydantic import BaseModel, Field
from typing import List, Dict, Any
from datetime import datetime

from app.config.settings import settings


class SessionState(BaseModel):
    """The ground-truth, persistent state of the session."""
    tenant: str = Field(default_factory=lambda: settings.app.default_tenant)

    # Timestamps
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class LinguisticContext(BaseModel):
    """The window of recent messages for linguistic grounding."""
    messages: List[Dict[str, Any]] = Field(default_factory=list)


class TurnScope(BaseModel):
    """A scratchpad for data related to the current turn."""
    user_input: str = ""
    response: str | None = None
    suggestions: List[str] = Field(default_factory=list)
    redirect_url: str | None = None
    next_node: str | None = None
    retrieved_context: str = ""
    detected_intent: str = "unknown"
    intent_reason: str = ""


class AgentState(BaseModel):
    """The complete, structured state for the workflow."""
    session_state: SessionState = Field(default_factory=SessionState)
    linguistic_context: LinguisticContext = Field(default_factory=LinguisticContext)
    turn_scope: TurnScope = Field(default_factory=TurnScope)

    # The LangGraph library requires a specific way to handle message accumulation
    # when using Pydantic models. We need to define how the 'messages' list is updated.
    # The library looks for a specially annotated property.
    # This is a bit of boilerplate required for compatibility.
    @property
    def messages(self) -> List[Dict[str, Any]]:
        return self.linguistic_context.messages

    @messages.setter
    def messages(self, value: List[Dict[str, Any]]):
        self.linguistic_context.messages = value
