import logging
from app.state import AgentState
from app.mcp_client import retrieve_context_via_mcp

logger = logging.getLogger(__name__)


async def mcp_retrieval_node_async(state: AgentState) -> AgentState:
    logger.info("Retrieving context via MCP...")
    query = (state.turn_scope.user_input or "").strip()
    if not query:
        state.turn_scope.retrieved_context = ""
        state.turn_scope.next_node = "generate_response"
        return state
    try:
        ctx = await retrieve_context_via_mcp(query, intent=state.turn_scope.detected_intent)
        state.turn_scope.retrieved_context = ctx or ""
    except Exception as e:
        logger.exception("MCP retrieval failed")
        state.turn_scope.retrieved_context = f"(MCP retrieval error: {e})"
    state.turn_scope.next_node = "generate_response"
    return state
