from langgraph.graph import END, START, StateGraph

from ci_triage_agent.agent.nodes import (
    analyze_logs,
    attempt_repair,
    check_repair_eligible,
    correlate_commits,
    fetch_commits,
    fetch_logs,
    human_approval,
    open_pull_request,
    propose_fix,
    route_after_analysis,
    route_after_approval,
    route_after_fetch_logs,
    route_after_repair,
    send_email,
)
from ci_triage_agent.agent.state import TriageState


def build_graph(checkpointer=None):
    """Compile the CI triage workflow.

    ``human_approval`` uses ``interrupt``, which needs a checkpointer. Pass one
    (e.g. ``MemorySaver()``) when running the graph yourself. ``langgraph dev``
    and LangGraph Platform supply their own, so the module-level ``graph``
    below is compiled without one.
    """
    workflow = StateGraph(TriageState)

    workflow.add_node("fetch_logs", fetch_logs)
    workflow.add_node("analyze_logs", analyze_logs)
    workflow.add_node("fetch_commits", fetch_commits)
    workflow.add_node("correlate_commits", correlate_commits)
    workflow.add_node("propose_fix", propose_fix)
    workflow.add_node("check_repair_eligible", check_repair_eligible)
    workflow.add_node("human_approval", human_approval)
    workflow.add_node("attempt_repair", attempt_repair)
    workflow.add_node("open_draft_pr", open_pull_request)
    workflow.add_node("send_email", send_email)

    workflow.add_edge(START, "fetch_logs")
    workflow.add_conditional_edges(
        "fetch_logs",
        route_after_fetch_logs,
        path_map={"build_failed": "analyze_logs", "nothing_to_triage": END},
    )
    workflow.add_conditional_edges(
        "analyze_logs",
        route_after_analysis,
        path_map={"low_confidence": "fetch_logs", "confident": "fetch_commits"},
    )
    workflow.add_edge("fetch_commits", "correlate_commits")
    workflow.add_edge("correlate_commits", "propose_fix")
    workflow.add_edge("propose_fix", "check_repair_eligible")
    workflow.add_edge("check_repair_eligible", "human_approval")
    workflow.add_conditional_edges(
        "human_approval",
        route_after_approval,
        path_map={"approved": "send_email", "repair": "attempt_repair", "rejected": END},
    )
    workflow.add_conditional_edges(
        "attempt_repair",
        route_after_repair,
        path_map={"pr": "open_draft_pr", "email": "send_email"},
    )
    workflow.add_edge("open_draft_pr", "send_email")
    workflow.add_edge("send_email", END)

    return workflow.compile(checkpointer=checkpointer)


# Exported for `langgraph dev` (see langgraph.json).
graph = build_graph()


def export_graph_png(path: str = "graph.png") -> None:
    """Render the graph to a PNG. Needs network access (mermaid.ink)."""
    graph.get_graph().draw_mermaid_png(output_file_path=path)


if __name__ == "__main__":
    print(graph.get_graph().draw_mermaid())
    export_graph_png()
