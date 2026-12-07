from typing import Any, Optional, TypedDict


class TriageState(TypedDict, total=False):
    """State shared by every node of the triage graph.

    LLM outputs (``analysis``, ``correlation``, ``fix``) are stored as plain
    dicts (``model_dump()``), so checkpoints serialize cleanly with any
    checkpointer. Validate them back with the models in ``schema_type.py``.
    """

    # --- inputs ---
    job_name: str
    build_number: Optional[int]
    repo_name: Optional[str]
    recipient_email: Optional[str]

    # --- fetch_logs ---
    build_status: str
    build_url: str
    raw_log: str
    log_truncated: bool
    log_attempts: int
    commit_sha: Optional[str]  # commit Jenkins built; anchors the commit window

    # --- analyze_logs / fetch_commits / correlate_commits / propose_fix ---
    analysis: dict[str, Any]
    commits: list[dict[str, Any]]
    commit_window: str  # "built_sha", "latest" (no SHA recorded) or "latest_fallback" (SHA unknown to GitHub)
    correlation: dict[str, Any]
    fix: dict[str, Any]

    # --- human_approval / send_email ---
    approved: bool
    email_sent: bool
