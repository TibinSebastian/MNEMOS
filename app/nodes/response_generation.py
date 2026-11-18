import logging
from app.state import AgentState
from app.services.chat_service import chat_service

logger = logging.getLogger(__name__)


def generate_response_node(state: AgentState) -> AgentState:
    """Generates a response using the ChatService (with MCP context)."""
    logger.info("Generating response...")

    if state.turn_scope.user_input and state.turn_scope.user_input.startswith("System:"):
        state.turn_scope.response = None
        state.turn_scope.next_node = "end"
        return state

    response = chat_service.generate_reply(
        user_input=state.turn_scope.user_input,
        history=state.linguistic_context.messages,
        extra_context=state.turn_scope.retrieved_context or "",
    )

    state.turn_scope.response = response
    state.turn_scope.next_node = "end"
    return state
