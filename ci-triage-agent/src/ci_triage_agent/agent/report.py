"""Deterministic formatting of the RCA email (no LLM involved)."""

from typing import Any, Mapping

MAX_SUBJECT_CHARS = 120


def _find_commit(state: Mapping[str, Any], sha: str | None) -> dict | None:
    if not sha:
        return None
    return next((c for c in state.get("commits", []) if c.get("sha") == sha), None)


def format_rca_email(state: Mapping[str, Any]) -> tuple[str, str]:
    """Build (subject, body) for the RCA email from the final graph state."""
    analysis = state["analysis"]
    correlation = state["correlation"]
    fix = state["fix"]

    job = state.get("job_name", "unknown-job")
    build = state.get("build_number", "?")

    subject = f"[CI Failure] {job} #{build} - {analysis['category']}: {analysis['error_summary']}"
    if len(subject) > MAX_SUBJECT_CHARS:
        subject = subject[: MAX_SUBJECT_CHARS - 3].rstrip() + "..."

    sha = correlation.get("culprit_sha")
    commit = _find_commit(state, sha)
    if commit:
        first_line = commit["message"].splitlines()[0] if commit["message"] else ""
        suspect = (
            f"{sha[:10]} by {commit['author']}\n"
            f"{first_line}\n"
            f"Confidence: {correlation['confidence']:.0%}\n"
            f"Why: {correlation['reasoning']}"
        )
    else:
        suspect = (
            "No commit could be tied to this failure with confidence.\n"
            f"Why: {correlation['reasoning']}"
        )

    built = state.get("commit_sha")
    window = state.get("commit_window")
    if window == "built_sha" and built:
        commits_line = f"Commits:   up to built commit {built[:10]}"
    elif window in ("latest", "latest_fallback"):
        reason = "Jenkins recorded no commit" if window == "latest" else f"built commit {(built or '')[:10]} not on GitHub"
        commits_line = f"Commits:   latest on default branch ({reason}); the culprit may be outside this window"
    else:
        commits_line = None

    sections = [
        "CI FAILURE - ROOT CAUSE ANALYSIS",
        "",
        f"Job:       {job}",
        f"Build:     #{build} ({state.get('build_status', 'unknown')})",
        f"URL:       {state.get('build_url') or 'n/a'}",
        f"Category:  {analysis['category']} (log analysis confidence {analysis['confidence']:.0%})",
        *([commits_line] if commits_line else []),
        "",
        "SUMMARY",
        analysis["error_summary"],
        "",
        "KEY ERROR LINE",
        analysis["key_error_line"],
        "",
        "SUSPECT COMMIT",
        suspect,
        "",
        "ROOT CAUSE",
        fix["root_cause"],
        "",
        "RECOMMENDED FIX",
        fix["suggested_fix"],
    ]
    if fix.get("patch"):
        sections += ["", "PROPOSED PATCH (review before applying)", fix["patch"]]
    if fix.get("needs_human_review"):
        sections += ["", "NOTE: the analysis flagged this fix as uncertain. Verify before acting."]

    return subject, "\n".join(sections)
