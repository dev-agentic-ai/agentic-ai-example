from typing import Any, Optional, TypedDict


class RepairState(TypedDict, total=False):
    """State of the Repair Agent subgraph.

    Separate from ``TriageState`` on purpose: the agent's messages and
    per-attempt data stay out of the parent checkpoint, which only receives
    ``repair_result``. Models are stored as plain dicts (``model_dump()``),
    like ``TriageState`` does; validate them back with ``repair/schema.py``.
    """

    # --- inputs (mapped from TriageState by the attempt_repair node) ---
    repo_name: str
    branch: str
    commit_sha: str                  # commit Jenkins built (the failing one)
    category: str                    # LogAnalysis.category
    analysis: dict[str, Any]         # LogAnalysis
    culprit: dict[str, Any]          # commit dict: sha, message, author, date, files
    rca: dict[str, Any]              # FixProposal: root_cause, suggested_fix, ...
    jenkins_signature: str           # error signature of the Jenkins log ("same error?" check)

    # --- prepare_sandbox / reproduce ---
    workdir: str                     # temp clone of the branch head
    head_sha: str                    # branch head the patch is made against
    allowed_paths: list[str]         # files the agent may edit
    culprit_diff: str                # full diff of the culprit commit, read from the sandbox clone
    baseline: dict[str, Any]         # BuildResult of the clean checkout
    last_checkpoint: Optional[str]   # git sha of the last patch the guard accepted
    warmed_from_parent: bool         # the offline-cache fallback ran (at most once per run)

    # --- agent loop (reset at the start of every attempt) ---
    # A plain list, not an add_messages reducer: each attempt starts from a
    # fresh, compact context, so nodes return the whole list explicitly.
    messages: list[Any]              # LangChain messages (System/Human/AI/Tool)
    attempt: int                     # 1-based
    tool_calls: int                  # in this attempt
    files_read: list[str]            # in this attempt; edit_file needs the file read first
    pending_summary: Optional[str]   # set when the model calls submit()

    # --- across attempts ---
    attempts: list[dict[str, Any]]   # Attempt
    labels: list[str]                # PR labels from the guard
    tokens: int
    cost_usd: float
    started_at: float                # time.monotonic() when the subgraph started

    # --- output ---
    repair_result: dict[str, Any]    # RepairResult
