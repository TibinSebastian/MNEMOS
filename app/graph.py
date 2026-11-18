import logging
from langgraph.graph import StateGraph, END

from app.state import AgentState
from app.nodes.supervisor import supervisor_agent
from app.nodes.intent_detect import intent_detect_node
from app.nodes.mcp_retrieval_async import mcp_retrieval_node_async
from app.nodes.response_generation import generate_response_node

logger = logging.getLogger(__name__)


def route_from_supervisor(state: AgentState) -> str:
    next_node = state.turn_scope.next_node or "end"
    logger.info(f"Supervisor routing to: {next_node}")
    return next_node


def create_workflow_graph():
    workflow = StateGraph(AgentState)
    workflow.add_node("supervisor", supervisor_agent)
    workflow.add_node("intent_detect", intent_detect_node)
    workflow.add_node("mcp_retrieval", mcp_retrieval_node_async)
    workflow.add_node("generate_response", generate_response_node)

    workflow.set_entry_point("supervisor")
    workflow.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {"intent_detect": "intent_detect", "end": END},
    )
    workflow.add_edge("intent_detect", "mcp_retrieval")
    workflow.add_edge("mcp_retrieval", "generate_response")
    workflow.add_edge("generate_response", END)
    return workflow.compile()
