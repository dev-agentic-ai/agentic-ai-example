"""Deterministic formatting of the RCA email (no LLM involved)."""

from typing import Any, Mapping, Optional

from ci_triage_agent.repair.explain import relation_sentences
from ci_triage_agent.repair.schema import RepairResult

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
    if state.get("repair_result"):
        culprit_sha = (state.get("correlation") or {}).get("culprit_sha")
        sections += ["", *_repair_section(state["repair_result"], state.get("pr"), culprit_sha)]

    return subject, "\n".join(sections)


MAX_DIFF_CHARS = 4000


def _repair_section(raw: Mapping[str, Any], pr: Optional[Mapping[str, Any]] = None,
                    culprit_sha: Optional[str] = None) -> list[str]:
    """The REPAIR ATTEMPT section, from a RepairResult dict and the PR outcome (if any)."""
    r = RepairResult.model_validate(raw)
    lines = ["REPAIR ATTEMPT", f"Status:    {r.status}: {r.reason}"]
    if r.status == "fixed":
        lines.append(f"Draft PR:  {_pr_line(pr)}")
    if r.files_changed:
        lines.append(f"Changed:   {', '.join(r.files_changed)}")
    for sentence in relation_sentences(r.culprit_relations, culprit_sha):
        lines.append(f"Relation:  {sentence.replace('`', '')}")
    if r.labels:
        lines.append(f"Labels:    {', '.join(r.labels)} (a test's expected value changed; check it's intended)")
    if r.attempts:
        cost = f", ${r.cost_usd:.2f}" if r.cost_usd else ""
        plural = "s" if len(r.attempts) != 1 else ""
        lines.append(f"Effort:    {len(r.attempts)} attempt{plural}, {r.tokens:,} tokens, {r.seconds:.0f} s{cost}")
    if r.status == "fixed":
        diff = r.diff if len(r.diff) <= MAX_DIFF_CHARS else r.diff[:MAX_DIFF_CHARS] + "\n[... diff cut]"
        where = "also in the draft PR" if pr and pr.get("url") else "not applied anywhere yet; review before using it"
        lines += ["", f"Verified patch ({where}):", diff.rstrip()]
    elif r.attempts:
        lines += ["", "Attempts:"]
        for a in r.attempts:
            if a.violations:
                outcome = "rejected by the guardrails: " + ", ".join(v.rule for v in a.violations)
            elif a.build is not None:
                outcome = "build passed" if a.build.passed else f"build failed: {a.build.error_signature}"
            else:
                outcome = "not built"
            lines.append(f"  {a.number}. {a.summary or '(no summary)'} -> {outcome}")
        lines += ["", "No patch is proposed."]
    return lines


def _pr_line(pr: Optional[Mapping[str, Any]]) -> str:
    if not pr:
        return "not opened (GITHUB_PR_TOKEN isn't set)"
    if pr.get("url"):
        kind = "draft" if pr.get("draft") else "marked [Draft]; drafts aren't available on this repo"
        return f"{pr['url']} ({kind}{'' if pr.get('created', True) else ', updated'})"
    return f"not opened ({pr.get('skipped') or pr.get('error') or 'unknown reason'})"
