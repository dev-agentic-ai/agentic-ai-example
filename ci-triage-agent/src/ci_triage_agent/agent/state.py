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
    branch: Optional[str]  # branch Jenkins built, e.g. "main"; None if not recorded
    jenkins_signature: str  # error signature of the FULL log (not the window); the repair compares it with its sandbox

    # --- analyze_logs / fetch_commits / correlate_commits / propose_fix ---
    analysis: dict[str, Any]
    commits: list[dict[str, Any]]
    commit_window: str  # "built_sha", "latest" (no SHA recorded) or "latest_fallback" (SHA unknown to GitHub)
    correlation: dict[str, Any]
    fix: dict[str, Any]

    # --- check_repair_eligible ---
    repair_eligible: bool
    repair_eligible_reason: str

    # --- human_approval / attempt_repair / send_email ---
    action: str  # "reject" | "email" | "repair"
    approved: bool  # True for "email" and "repair" (kept for existing readers)
    repair_result: dict[str, Any]  # RepairResult.model_dump(); validate with repair/schema.py
    repair_workdir: Optional[str]  # sandbox with a verified fix, kept for the PR step; None after it
    pr: dict[str, Any]  # PrOutcome.as_dict(): url, branch, created, draft, skipped, error
    email_sent: bool
