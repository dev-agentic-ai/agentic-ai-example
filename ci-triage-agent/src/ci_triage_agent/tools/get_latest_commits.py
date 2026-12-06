"""Deprecated shim: the implementation lives in ``github_tool.py``.

This file used to hold a second, separate ``get_latest_commits``. It is safe to
delete.
"""

from ci_triage_agent.tools.github_tool import get_latest_commits

__all__ = ["get_latest_commits"]
