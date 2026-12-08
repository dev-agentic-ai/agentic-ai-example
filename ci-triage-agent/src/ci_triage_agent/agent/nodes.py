"""Graph nodes and routing functions.

Code nodes (fetch_*, send_email) call the integration functions directly.
LLM nodes (analyze_logs, correlate_commits, propose_fix) each use their own
prompt, schema and model. human_approval pauses the graph with ``interrupt``.

The Repair Agent hooks in at two points: ``check_repair_eligible`` before the
approval (so the reviewer is only offered a repair that makes sense) and
``attempt_repair`` after it (only when the reviewer chose "repair").
"""

import logging
from pathlib import Path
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
from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import GitHubError, ToolError
from ci_triage_agent.repair.eligibility import check_repair_eligible as _assess_repair
from ci_triage_agent.repair.eligibility import jenkins_signature
from ci_triage_agent.repair import gitrepo
from ci_triage_agent.repair.graph import run_repair_default
from ci_triage_agent.repair.pr import PrOutcome, PrRequest, open_draft_pr
from ci_triage_agent.repair.schema import RepairResult
from ci_triage_agent.tools import get_jenkins_logs, get_latest_commits, send_rca_email
from ci_triage_agent.tools.jenkins_tool import later_green_build

logger = logging.getLogger(__name__)

# Log window (in lines) per fetch attempt. A low-confidence analysis of a
# truncated log is retried with the next, larger window.
LOG_WINDOWS = (80, 300, 2000)
MIN_LOG_CONFIDENCE = 0.6
COMMITS_TO_FETCH = 10
FAILED_STATUSES = {"FAILURE", "UNSTABLE"}
APPROVE_WORDS = {"approve", "approved", "yes", "y"}
ACTIONS = ("reject", "email", "repair")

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
        "branch": build.branch,
        # From the whole log: the failing-test summary can sit above the window triage reads
        # (build_24: 80 lines held only Spring stack traces), and the repair must not depend on that.
        "jenkins_signature": jenkins_signature(redact_secrets(build.full_log or build.log)),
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


def check_repair_eligible(state: TriageState) -> dict:
    """Decide before the approval whether "Attempt repair" will be offered.

    ``later_green_build`` is the module-level import, so tests and the eval
    harness can patch it like ``get_jenkins_logs``. Never raises: a Jenkins
    failure keeps the repair eligible (the sandbox reproduction catches an
    existing fix anyway).
    """
    result = _assess_repair(state, find_later_green=later_green_build)
    logger.info("Repair %s: %s", "offered" if result.eligible else "not offered", result.reason)
    return {"repair_eligible": result.eligible, "repair_eligible_reason": result.reason}


def repair_inputs(state: TriageState) -> dict:
    """Map the triage state onto the Repair Agent's inputs."""
    culprit_sha = (state.get("correlation") or {}).get("culprit_sha")
    culprit = next((c for c in state.get("commits", []) if c.get("sha") == culprit_sha), {"sha": culprit_sha})
    return {
        "repo_name": state.get("repo_name") or get_settings().github_default_repo,
        "branch": state.get("branch"),
        "commit_sha": state.get("commit_sha"),
        "category": (state.get("analysis") or {}).get("category"),
        "analysis": state.get("analysis") or {},
        "culprit": {k: culprit.get(k) for k in ("sha", "message", "author", "date")},  # the full diff comes from git
        "rca": state.get("fix") or {},
        "jenkins_signature": state.get("jenkins_signature") or jenkins_signature(state.get("raw_log") or ""),
    }


def attempt_repair(state: TriageState) -> dict:
    """Run the Repair Agent. Never raises: the RCA email must still go out."""
    try:
        inputs = repair_inputs(state)
        metadata = {"job": state.get("job_name"), "build": state.get("build_number")}
        run = run_repair_default(inputs, metadata=metadata)
        result, workdir = run.result, run.workdir
    except Exception as exc:  # run_repair_default doesn't raise; this guards the mapping and imports
        logger.exception("Repair attempt failed before it could start")
        result = RepairResult(status="error", reason=f"repair couldn't start: {type(exc).__name__}: {exc}")
        workdir = None
    logger.info("Repair attempt: %s (%s)", result.status, result.reason)
    return {"repair_result": result.model_dump(), "repair_workdir": workdir}


def pr_request(state: TriageState) -> PrRequest:
    """Map the triage state onto a draft PR request."""
    culprit_sha = (state.get("correlation") or {}).get("culprit_sha")
    culprit = next((c for c in state.get("commits", []) if c.get("sha") == culprit_sha), {})
    return PrRequest(
        repo=state.get("repo_name") or get_settings().github_default_repo,
        base_branch=state.get("branch"),
        workdir=state["repair_workdir"],
        job=state.get("job_name", "job"),
        build=state.get("build_number"),
        build_url=state.get("build_url", ""),
        culprit_sha=culprit_sha,
        culprit_message=culprit.get("message", ""),
        root_cause=(state.get("fix") or {}).get("root_cause", ""),
        result=RepairResult.model_validate(state["repair_result"]),
    )


def open_pull_request(state: TriageState) -> dict:
    """Open (or update) a draft PR for a verified repair, then always remove the sandbox.

    Asks Jenkins once more first: if a later build of the branch passed while
    the repair ran, someone else fixed it and no PR is opened. Never raises.
    """
    workdir = state.get("repair_workdir")
    try:
        job, build, branch = state.get("job_name"), state.get("build_number"), state.get("branch")
        later = None
        if job and build is not None:
            try:
                later = later_green_build(job, int(build), branch)
            except ToolError as exc:  # fail open, like the eligibility check
                logger.warning("Couldn't re-check for a later green build: %s", exc)
        if later is not None:
            outcome = PrOutcome(skipped=f"build #{later} on {branch or 'this job'} passed while the repair ran")
        else:
            outcome = open_draft_pr(pr_request(state))
    except Exception as exc:  # open_draft_pr doesn't raise; this guards the mapping
        logger.exception("Draft PR step failed")
        outcome = PrOutcome(error=f"{type(exc).__name__}: {exc}")
    finally:
        if workdir:
            gitrepo.remove(Path(workdir))
    logger.info("Draft PR: %s", outcome.describe())
    return {"pr": outcome.as_dict(), "repair_workdir": None}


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
    eligible = bool(state.get("repair_eligible"))
    decision = interrupt(
        {
            "job": state["job_name"],
            "build": state.get("build_number"),
            "category": state["analysis"]["category"],
            "culprit_sha": state["correlation"].get("culprit_sha"),
            "root_cause": fix["root_cause"],
            "suggested_fix": fix["suggested_fix"],
            "needs_human_review": fix["needs_human_review"],
            "repair_eligible": eligible,
            "repair_eligible_reason": state.get("repair_eligible_reason", ""),
            "actions": list(ACTIONS) if eligible else ["reject", "email"],
        }
    )
    action = parse_action(decision)
    return {"action": action, "approved": action in ("email", "repair")}


def parse_action(decision) -> str:
    """Resume value -> "reject" | "email" | "repair".

    Accepts ``{"action": ...}`` and the older plain strings ("approve", "yes",
    "y" mean email). Anything unknown is a rejection: the safe default.
    """
    if isinstance(decision, dict):
        action = str(decision.get("action", "")).strip().lower()
        return action if action in ACTIONS else "reject"
    word = str(decision).strip().lower()
    if word in APPROVE_WORDS:
        return "email"
    return word if word in ACTIONS else "reject"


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


def route_after_repair(state: TriageState) -> str:
    """A kept sandbox means a verified fix and a PR token: open the PR first."""
    return "pr" if state.get("repair_workdir") else "email"


def route_after_approval(state: TriageState) -> str:
    """"approved" (email), "repair" or "rejected".

    A repair answer when no repair was offered is downgraded to email: the
    resume value comes from outside the graph, so it isn't trusted.
    """
    action = state.get("action") or ("email" if state.get("approved") else "reject")
    if action == "repair":
        return "repair" if state.get("repair_eligible") else "approved"
    return "approved" if action == "email" else "rejected"
