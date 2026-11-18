import logging
import asyncio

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
        ctx = await retrieve_context_via_mcp(query)
        state.turn_scope.retrieved_context = ctx or ""
    except Exception as e:
        logger.exception("MCP retrieval failed")
        state.turn_scope.retrieved_context = f"(MCP retrieval error: {e})"
    state.turn_scope.next_node = "generate_response"
    return state


def mcp_retrieval_node(state: AgentState) -> AgentState:
    """Sync wrapper for LangGraph node."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        # This should not happen with current sync graph.invoke usage; run in a new thread
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as ex:
            fut = ex.submit(asyncio.run, mcp_retrieval_node_async(state))
            return fut.result()
    return asyncio.run(mcp_retrieval_node_async(state))
