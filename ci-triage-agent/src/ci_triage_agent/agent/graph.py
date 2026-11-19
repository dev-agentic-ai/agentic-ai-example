from langgraph.graph import START, StateGraph
from langgraph.prebuilt import tools_condition

from ci_triage_agent.agent.nodes import agent_node, tool_node
from ci_triage_agent.agent.state import AgentState


def build_graph():
    """Compile the CI triage StateGraph."""
    workflow = StateGraph(AgentState)

    # Register nodes
    workflow.add_node("agent", agent_node)
    workflow.add_node("tools", tool_node)

    # Entry point -> agent
    workflow.add_edge(START, "agent")

    # If Gemini emits tool_calls -> route to "tools"; otherwise -> END
    workflow.add_conditional_edges(
        "agent",
        tools_condition,
    )

    # After tools finish executing -> return outputs to "agent"
    workflow.add_edge("tools", "agent")

    return workflow.compile()


# Exported compiled graph for main.py and `langgraph dev`
graph = build_graph()