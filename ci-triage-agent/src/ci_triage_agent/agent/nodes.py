"""Graph nodes and routing functions.

Code nodes (fetch_*, send_email) call the integration functions directly.
LLM nodes (analyze_logs, correlate_commits, propose_fix) each use their own
prompt, schema and model. human_approval pauses the graph with ``interrupt``.
"""

import logging
from typing import Optional

from langgraph.types import interrupt

from ci_triage_agent.agent import models
from ci_triage_agent.agent.prompts import ANALYZE_SYSTEM, CORRELATE_SYSTEM, FIX_SYSTEM
from ci_triage_agent.agent.report import format_rca_email
from ci_triage_agent.agent.schema_type import (
    Correlation,
    CorrelateInput,
    FixInput,
    LogAnalysis,
)
from ci_triage_agent.agent.security import redact_secrets
from ci_triage_agent.agent.state import TriageState
from ci_triage_agent.errors import GitHubError
from ci_triage_agent.tools import get_jenkins_logs, get_latest_commits, send_rca_email

logger = logging.getLogger(__name__)

# Log window (in lines) per fetch attempt. A low-confidence analysis of a
# truncated log is retried with the next, larger window.
LOG_WINDOWS = (80, 300, 2000)
MIN_LOG_CONFIDENCE = 0.6
COMMITS_TO_FETCH = 10
FAILED_STATUSES = {"FAILURE", "UNSTABLE"}
APPROVE_WORDS = {"approve", "approved", "yes", "y"}

NO_CULPRIT_CATEGORIES = {"infra", "flaky"}


# --------------------------------------------------------------------------
# Code nodes
# --------------------------------------------------------------------------
def fetch_logs(state: TriageState) -> dict:
    """Fetch the Jenkins build, widening the log window on each retry."""
    attempt = state.get("log_attempts", 0)
    window = LOG_WINDOWS[min(attempt, len(LOG_WINDOWS) - 1)]
    build = get_jenkins_logs(state["job_name"], state.get("build_number"), max_lines=window)
    logger.info("Fetched %s #%s (%s), window=%d lines", build.job_name, build.build_number, build.status, window)
    return {
        "build_number": build.build_number,
        "build_status": build.status,
        "build_url": build.url,
        "raw_log": redact_secrets(build.log),  # redact before any LLM sees it
        "log_truncated": build.log_truncated,
        "commit_sha": build.commit_sha,
    }


def fetch_commits(state: TriageState) -> dict:
    """Fetch the commits leading up to the commit Jenkins built.

    Starting at the built SHA, not today's branch head, keeps later pushes
    (including the fix) out of the window when an older build is triaged.
    Falls back to the latest commits when Jenkins recorded no SHA or GitHub
    doesn't know it (e.g. never pushed); ``commit_window`` records which.
    """
    repo, sha = state.get("repo_name"), state.get("commit_sha")
    if sha:
        try:
            commits = get_latest_commits(repo, count=COMMITS_TO_FETCH, sha=sha)
            return {"commits": commits, "commit_window": "built_sha"}
        except GitHubError as exc:
            logger.warning("Built commit %s not found on GitHub (%s); using latest commits instead", sha[:7], exc)
            window = "latest_fallback"
    else:
        logger.warning("Jenkins recorded no commit SHA for this build; using latest commits instead")
        window = "latest"
    commits = get_latest_commits(repo, count=COMMITS_TO_FETCH)
    return {"commits": commits, "commit_window": window}


def send_email(state: TriageState) -> dict:
    if state.get("email_sent"):  # idempotent within a run
        return {}
    subject, body = format_rca_email(state)
    recipient = send_rca_email(subject, body, recipient=state.get("recipient_email"))
    logger.info("RCA email sent to %s", recipient)
    return {"email_sent": True}


# --------------------------------------------------------------------------
# LLM nodes
# --------------------------------------------------------------------------
def analyze_logs(state: TriageState) -> dict:
    result = models.analyze_llm().invoke(
        [
            ("system", ANALYZE_SYSTEM),
            ("human", f"<build_log>\n{state['raw_log']}\n</build_log>"),
        ]
    )
    return {
        "analysis": result.model_dump(),
        "log_attempts": state.get("log_attempts", 0) + 1,
    }


def _resolve_sha(returned: Optional[str], commits: list[dict]) -> Optional[str]:
    """Map the model's SHA onto a real commit SHA, or None if it is unknown.

    Accepts an exact SHA or a unique prefix of at least 7 characters.
    """
    if not returned:
        return None
    returned = returned.strip()
    shas = [c["sha"] for c in commits]
    if returned in shas:
        return returned
    if len(returned) >= 7:
        matches = [s for s in shas if s.startswith(returned)]
        if len(matches) == 1:
            return matches[0]
    return None


def correlate_commits(state: TriageState) -> dict:
    commits = state.get("commits", [])
    category = state["analysis"]["category"]

    if category in NO_CULPRIT_CATEGORIES:
        skipped = Correlation(
            culprit_sha=None,
            reasoning=f"Failure classified as '{category}', which isn't caused by a code change; no commit blamed.",
            confidence=1.0,
        )
        return {"correlation": skipped.model_dump()}
    
    if not commits:
        none_found = Correlation(
            culprit_sha=None,
            reasoning="No recent commits were available to correlate.",
            confidence=0.0,
        )
        return {"correlation": none_found.model_dump()}

    payload = CorrelateInput(failure=LogAnalysis(**state["analysis"]), commits=commits)
    result = models.correlate_llm().invoke(
        [
            ("system", CORRELATE_SYSTEM),
            ("human", payload.model_dump_json(indent=2)),
        ]
    )

    # Guard against hallucinated SHAs.
    resolved = _resolve_sha(result.culprit_sha, commits)
    if result.culprit_sha and not resolved:
        result.reasoning += " (Model returned an unknown SHA; discarded.)"
    result.culprit_sha = resolved
    return {"correlation": result.model_dump()}


def propose_fix(state: TriageState) -> dict:
    correlation = state["correlation"]
    culprit = next(
        (c for c in state.get("commits", []) if c["sha"] == correlation.get("culprit_sha")),
        None,
    )
    payload = FixInput(
        failure=LogAnalysis(**state["analysis"]),
        culprit_commit=culprit,
        correlation_reasoning=correlation["reasoning"],
    )
    result = models.fix_llm().invoke(
        [
            ("system", FIX_SYSTEM),
            ("human", payload.model_dump_json(indent=2)),
        ]
    )
    return {"fix": result.model_dump()}


# --------------------------------------------------------------------------
# Human in the loop
# --------------------------------------------------------------------------
def human_approval(state: TriageState) -> dict:
    """Pause until a person approves or rejects the RCA. Needs a checkpointer."""
    fix = state["fix"]
    decision = interrupt(
        {
            "job": state["job_name"],
            "build": state.get("build_number"),
            "category": state["analysis"]["category"],
            "culprit_sha": state["correlation"].get("culprit_sha"),
            "root_cause": fix["root_cause"],
            "suggested_fix": fix["suggested_fix"],
            "needs_human_review": fix["needs_human_review"],
        }
    )
    return {"approved": str(decision).strip().lower() in APPROVE_WORDS}


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------
def route_after_fetch_logs(state: TriageState) -> str:
    """Only failed builds are triaged; passing or running builds end here."""
    return "build_failed" if state.get("build_status") in FAILED_STATUSES else "nothing_to_triage"


def route_after_analysis(state: TriageState) -> str:
    """Re-fetch a wider log window when confidence is low and the log was cut."""
    low_confidence = state["analysis"]["confidence"] < MIN_LOG_CONFIDENCE
    can_widen = state.get("log_truncated", False) and state.get("log_attempts", 0) < len(LOG_WINDOWS)
    return "low_confidence" if low_confidence and can_widen else "confident"


def route_after_approval(state: TriageState) -> str:
    return "approved" if state.get("approved") else "rejected"
