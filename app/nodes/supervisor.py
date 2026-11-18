import logging
from app.state import AgentState

logger = logging.getLogger(__name__)


def supervisor_agent(state: AgentState) -> AgentState:
    """Route: retrieve context via MCP, then generate response."""
    logger.info("Analyzing current state...")

    if state.turn_scope.response:
        logger.info("Response already present. Ending turn.")
        state.turn_scope.next_node = "end"
        return state

    logger.info("Routing to: intent_detect")
    state.turn_scope.next_node = "intent_detect"
    return state
