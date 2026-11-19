from typing import Optional

from langgraph.graph import MessagesState


class AgentState(MessagesState):
    """Shared graph state for the CI triage workflow."""

    job_name: Optional[str]
    build_number: Optional[int]
    repo_name: Optional[str]
    recipient_email: Optional[str]