import logging
from app.state import AgentState
from app.services.intent_service import infer_intent

logger = logging.getLogger(__name__)


def intent_detect_node(state: AgentState) -> AgentState:
    logger.info("Detecting intent (LLM-inferred)...")
    query = (state.turn_scope.user_input or "").strip()
    if not query or query.startswith("System:"):
        state.turn_scope.detected_intent = "system"
        state.turn_scope.intent_reason = ""
        state.turn_scope.next_node = "mcp_retrieval"
        return state
    history = state.linguistic_context.messages or []
    intent, reason = infer_intent(query, history=history)
    state.turn_scope.detected_intent = intent or "unknown"
    state.turn_scope.intent_reason = reason or ""
    logger.info(f"Detected intent: {state.turn_scope.detected_intent} ({state.turn_scope.intent_reason})")
    state.turn_scope.next_node = "mcp_retrieval"
    return state
