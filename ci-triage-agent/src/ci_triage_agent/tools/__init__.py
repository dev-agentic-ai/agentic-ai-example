"""Integration functions called directly by the fixed graph nodes.

These are plain functions, not LangChain ``@tool`` objects: the LLM never
chooses to call them, and ``send_rca_email`` in particular is never exposed to
a model. Wrap one with ``langchain_core.tools.tool(fn)`` if you later add a
bounded, read-only investigation step that does need tool calling.
"""

from ci_triage_agent.tools.email_tool import send_rca_email
from ci_triage_agent.tools.github_tool import get_latest_commits
from ci_triage_agent.tools.jenkins_tool import JenkinsBuild, get_jenkins_logs

__all__ = [
    "JenkinsBuild",
    "get_jenkins_logs",
    "get_latest_commits",
    "send_rca_email",
]
