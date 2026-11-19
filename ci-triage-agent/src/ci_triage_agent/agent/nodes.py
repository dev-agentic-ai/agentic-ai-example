import logging

from langchain_core.messages import SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.prebuilt import ToolNode

from ci_triage_agent.agent.prompts import SYSTEM_PROMPT
from ci_triage_agent.agent.state import AgentState
from ci_triage_agent.config import settings
from ci_triage_agent.tools import ALL_TOOLS

logger = logging.getLogger(__name__)


def _build_llm() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.gemini_api_key,
        temperature=0,
        max_retries=2,
    )


llm_with_tools = _build_llm().bind_tools(ALL_TOOLS)


def agent_node(state: AgentState) -> dict:
    """Invoke Gemini with the system prompt, optional context hints, and tool definitions."""
    context_lines: list[str] = []
    if state.get("job_name"):
        context_lines.append(f"- Target Jenkins Job: {state['job_name']}")
    if state.get("build_number") is not None:
        context_lines.append(f"- Target Build Number: #{state['build_number']}")
    if state.get("repo_name"):
        context_lines.append(f"- Target GitHub Repo: {state['repo_name']}")
    if state.get("recipient_email"):
        context_lines.append(f"- Override Alert Recipient: {state['recipient_email']}")

    full_system_prompt = SYSTEM_PROMPT
    if context_lines:
        full_system_prompt += "\n\nProvided Context:\n" + "\n".join(context_lines)

    messages = [SystemMessage(content=full_system_prompt), *state["messages"]]

    logger.debug("Invoking Gemini (%s) with %d messages", settings.gemini_model, len(messages))
    response = llm_with_tools.invoke(messages)
    return {"messages": [response]}


# Prebuilt ToolNode executes whichever tool_calls Gemini emits and returns ToolMessages
tool_node = ToolNode(tools=ALL_TOOLS)