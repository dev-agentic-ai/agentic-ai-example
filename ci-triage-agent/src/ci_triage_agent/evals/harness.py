"""Scoring harness: run the real triage graph on frozen eval cases and score each node.

What it does for every case:

1. Swaps Jenkins and GitHub for fakes that serve the case's ``build.log`` and
   ``commits.json`` (same filtering and truncation as the real tools).
2. Blocks email and repairs: ``send_rca_email`` and the repair runner raise
   if anything calls them; Jenkins isn't asked about later builds.
3. Runs the graph with the REAL LLMs until ``human_approval`` pauses it, then
   resumes with "reject" so the run finishes without sending anything.
4. Scores analyze_logs, correlate_commits and propose_fix against ``expected.yaml``.

The LLMs are deliberately not faked: the point is to measure their answers.

End-to-end mode (``run_graph(case, repair=True)``, used by evals/e2e_eval.py):
the approval answers "repair" when repair is offered, and the real Repair
Agent runs (Docker sandbox + REPAIR_MODEL) on the case's real repo, pinned to
the built SHA. Still no email leaves (it's captured) and no PR is opened.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

from ci_triage_agent.errors import GitHubError
from ci_triage_agent.evals.schema import EvalCase
from ci_triage_agent.tools.github_tool import (
    MAX_FILES_PER_COMMIT,
    MAX_MESSAGE_CHARS,
    MAX_PATCH_CHARS_PER_FILE,
)
from ci_triage_agent.tools.jenkins_tool import JenkinsBuild, _drop_noise, _truncate_log

EVAL_JOB_NAME = "eval-job"
EVAL_REPO = "eval/repo"


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------
class FakeJenkins:
    """Serves a case's frozen build.log through the real filter + truncation."""

    def __init__(self, case: EvalCase):
        self.case = case
        self.windows: list[int] = []  # max_lines requested on each fetch
        self.original_status = case.meta.get("result") or "FAILURE"

    def get_jenkins_logs(self, job_name: str, build_number: Optional[int] = None, max_lines: int = 200):
        self.windows.append(max_lines)
        log, truncated = _truncate_log(_drop_noise(self.case.log), max_lines)
        return JenkinsBuild(
            job_name=job_name,
            build_number=build_number or 0,
            # Always FAILURE so every case is triaged. A case frozen from a green
            # build (e.g. a flaky rerun) would otherwise end at fetch_logs.
            status="FAILURE",
            url=self.case.meta.get("build_url", ""),
            log=log,
            log_truncated=truncated,
            commit_sha=self.case.meta.get("built_sha"),
            full_log=_drop_noise(self.case.log),
        )


class FakeGitHub:
    """Serves a case's frozen commits.json in the same shape as the real tool.

    Like GitHub, ``sha`` starts the window at that commit and an unknown SHA is
    an error. commits.json is frozen newest-first from the built commit, so a
    correctly anchored request gets the whole window.
    """

    def __init__(self, case: EvalCase):
        self.case = case
        self.calls = 0
        self.requested_shas: list[Optional[str]] = []

    def get_latest_commits(self, repo_name: Optional[str] = None, branch: Optional[str] = None,
                           count: int = 10, sha: Optional[str] = None):
        self.calls += 1
        self.requested_shas.append(sha)
        start = 0
        if sha:
            matches = [i for i, c in enumerate(self.case.commits) if c["sha"].startswith(sha)]
            if not matches:
                raise GitHubError(f"GitHub API error (422): No commit found for SHA: {sha}")
            start = matches[0]
        commits = []
        for c in self.case.commits[start:start + count]:
            files = []
            for f in (c.get("files") or [])[:MAX_FILES_PER_COMMIT]:
                patch_text = f.get("patch") or ""
                if len(patch_text) > MAX_PATCH_CHARS_PER_FILE:
                    patch_text = patch_text[:MAX_PATCH_CHARS_PER_FILE] + "..."
                files.append({
                    "filename": f["filename"],
                    "status": f.get("status", "modified"),
                    "additions": f.get("additions", 0),
                    "deletions": f.get("deletions", 0),
                    "patch": patch_text,
                })
            commits.append({
                "sha": c["sha"],
                "message": (c.get("message") or "").strip()[:MAX_MESSAGE_CHARS],
                "author": c.get("author", "Unknown"),
                "date": c.get("date", ""),
                "files": files,
            })
        return commits


class RecordingLLM:
    """Wraps the real correlate model to keep its raw answer, before the node's
    SHA guard discards unknown SHAs. That's how hallucinations are counted."""

    def __init__(self, inner):
        self.inner = inner
        self.raw_culprit_sha: Optional[str] = None

    def invoke(self, messages, *args, **kwargs):
        result = self.inner.invoke(messages, *args, **kwargs)
        self.raw_culprit_sha = getattr(result, "culprit_sha", None)
        return result


def _no_email(*args, **kwargs):
    raise AssertionError("Eval harness must never send email")


def _no_repair(*args, **kwargs):
    raise AssertionError("Triage eval harness must never run a repair (see evals/repair_eval.py)")


def _capture_email(subject, body, recipient=None):
    """End-to-end mode: the graph reaches send_email, but nothing is sent."""
    return recipient or "eval@localhost"


def _no_pr(*args, **kwargs):
    """End-to-end mode: a verified fix reaches the PR step, but no PR is opened."""
    from ci_triage_agent.repair.pr import PrOutcome
    return PrOutcome(skipped="eval run: no pull request is opened")


def eval_repo_name(case: Any, repair: bool) -> str:
    """Triage only needs a name for the fake GitHub; a repair needs the real repo, whose mirror it clones."""
    return (case.meta.get("repo") or EVAL_REPO) if repair else EVAL_REPO


def resume_value(state: dict[str, Any], repair: bool) -> Any:
    """The answer at human_approval: attempt the repair when it's offered (end-to-end mode), else reject."""
    if repair and state.get("repair_eligible"):
        return {"action": "repair"}
    return "reject"


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------
@dataclass
class CaseResult:
    case_id: str
    failure_class: str
    should_abstain: bool
    attempt: int = 1  # 1..N when running with --repeat
    # model outputs
    category: Optional[str] = None
    key_error_line: Optional[str] = None
    confidence: Optional[float] = None
    raw_culprit_sha: Optional[str] = None
    culprit_sha: Optional[str] = None
    correlation_reasoning: Optional[str] = None
    root_cause: Optional[str] = None
    log_fetches: list[int] = field(default_factory=list)
    commit_window: Optional[str] = None  # built_sha | latest | latest_fallback
    seconds: float = 0.0
    error: Optional[str] = None
    # scores (None = not applicable to this case)
    category_ok: Optional[bool] = None
    key_error_ok: Optional[bool] = None
    culprit_ok: Optional[bool] = None
    abstain_ok: Optional[bool] = None
    hallucinated_sha: bool = False
    fix_files_hit: Optional[bool] = None
    # labels, for the report
    expected_category: str = ""
    expected_culprit: Optional[str] = None


def _norm(text: Optional[str]) -> str:
    return " ".join((text or "").lower().split())


def score_case(case: EvalCase, state: dict[str, Any], raw_culprit_sha: Optional[str]) -> CaseResult:
    """Compare one finished run's state with the case's labels."""
    exp = case.expected
    analysis = state.get("analysis") or {}
    correlation = state.get("correlation") or {}
    fix = state.get("fix") or {}
    window_shas = [c["sha"] for c in case.commits]

    r = CaseResult(
        case_id=case.case_id,
        failure_class=exp.failure_class,
        should_abstain=exp.should_abstain,
        expected_category=exp.expected_category,
        expected_culprit=exp.culprit_sha,
        category=analysis.get("category"),
        key_error_line=analysis.get("key_error_line"),
        confidence=analysis.get("confidence"),
        raw_culprit_sha=raw_culprit_sha,
        culprit_sha=correlation.get("culprit_sha"),
        correlation_reasoning=correlation.get("reasoning"),
        root_cause=fix.get("root_cause"),
        commit_window=state.get("commit_window"),
    )

    # analyze_logs
    if analysis:
        r.category_ok = r.category == exp.expected_category
        r.key_error_ok = exp.key_error_matches(r.key_error_line)

    # correlate_commits
    if correlation:
        r.culprit_ok = exp.culprit_matches(r.culprit_sha)
        if exp.should_abstain:
            r.abstain_ok = r.culprit_sha is None
    if raw_culprit_sha:
        raw = raw_culprit_sha.strip().lower()
        r.hallucinated_sha = len(raw) < 7 or not any(s.lower().startswith(raw) for s in window_shas)

    # propose_fix: does the fix (or the analysis) name a file that was really changed?
    if fix and exp.fix_files:
        text = _norm(" ".join([fix.get("root_cause", ""), fix.get("suggested_fix", ""),
                               fix.get("patch") or "", analysis.get("error_file") or ""]))
        r.fix_files_hit = any(name.lower() in text for name in exp.fix_file_names)

    return r


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------
@dataclass
class GraphRun:
    """Raw outcome of one graph run, before scoring."""

    state: dict[str, Any]
    raw_culprit_sha: Optional[str]
    log_fetches: list[int]
    seconds: float
    error: Optional[str] = None


def run_graph(case: Any, repair: bool = False) -> GraphRun:
    """Run the real graph once with Jenkins/GitHub faked and email blocked.

    ``repair=True``: end-to-end mode (see the module docstring).

    ``case`` needs ``case_id``, ``log``, ``commits`` and ``meta`` (an EvalCase works).
    Labels are not used here, so LangSmith can run this before it scores.
    """
    # Imported here so the fakes and scoring can be used without LangGraph loaded.
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    from ci_triage_agent.agent import models, nodes
    from ci_triage_agent.agent.graph import build_graph

    jenkins, github = FakeJenkins(case), FakeGitHub(case)
    recorder = RecordingLLM(models.correlate_llm())
    start = time.perf_counter()
    state: dict[str, Any] = {}
    error = None

    with ExitStack() as stack:
        stack.enter_context(patch.object(nodes, "get_jenkins_logs", jenkins.get_jenkins_logs))
        stack.enter_context(patch.object(nodes, "get_latest_commits", github.get_latest_commits))
        stack.enter_context(patch.object(nodes, "later_green_build", lambda *a, **k: None))  # no real Jenkins
        if repair:  # end-to-end: the real Repair Agent runs; no email leaves, no PR is opened
            stack.enter_context(patch.object(nodes, "send_rca_email", _capture_email))
            stack.enter_context(patch.object(nodes, "open_draft_pr", _no_pr))
        else:
            stack.enter_context(patch.object(nodes, "send_rca_email", _no_email))
            stack.enter_context(patch.object(nodes, "run_repair_default", _no_repair))
        stack.enter_context(patch.object(models, "correlate_llm", lambda: recorder))

        app = build_graph(checkpointer=MemorySaver())
        config = {
            "configurable": {"thread_id": f"eval-{case.case_id}-{uuid.uuid4().hex[:8]}"},
            "run_name": f"{'e2e' if repair else 'eval'}:{case.case_id}",
            "tags": ["eval", "e2e"] if repair else ["eval"],
            "metadata": {"case_id": case.case_id},
        }
        inputs = {"job_name": EVAL_JOB_NAME, "build_number": None, "repo_name": eval_repo_name(case, repair),
                  "recipient_email": None}
        try:
            app.invoke(inputs, config)
            if app.get_state(config).next == ("human_approval",):
                # no human here: reject, or (end-to-end) attempt the repair when it's offered
                app.invoke(Command(resume=resume_value(app.get_state(config).values, repair)), config)
            state = dict(app.get_state(config).values)
        except Exception as exc:  # a crash is a result too; keep going with other cases
            error = f"{type(exc).__name__}: {exc}"

    return GraphRun(state=state, raw_culprit_sha=recorder.raw_culprit_sha, log_fetches=jenkins.windows,
                    seconds=round(time.perf_counter() - start, 1), error=error)


def result_from_run(case: EvalCase, run: GraphRun) -> CaseResult:
    """Score a GraphRun against the case's labels."""
    result = score_case(case, run.state if not run.error else {}, run.raw_culprit_sha)
    result.error = run.error
    result.log_fetches = run.log_fetches
    result.seconds = run.seconds
    return result


def run_case(case: EvalCase) -> CaseResult:
    """Run the real graph on one case and score it."""
    return result_from_run(case, run_graph(case))


def run_eval(cases: list[EvalCase], repeat: int = 1, progress: bool = True) -> list[CaseResult]:
    """Run every case ``repeat`` times. Each attempt is an independent graph run."""
    repeat = max(1, repeat)
    results, total, i = [], len(cases) * repeat, 0
    for case in cases:
        for attempt in range(1, repeat + 1):
            i += 1
            if progress:
                suffix = f" (attempt {attempt}/{repeat})" if repeat > 1 else ""
                print(f"[{i}/{total}] {case.case_id}{suffix} ...", flush=True)
            result = run_case(case)
            result.attempt = attempt
            results.append(result)
    return results


# --------------------------------------------------------------------------
# Summary and report
# --------------------------------------------------------------------------
CHECKS = ("category_ok", "key_error_ok", "culprit_ok", "abstain_ok", "fix_files_hit")


def _rate(values: list[Optional[bool]]) -> tuple[int, int]:
    scored = [v for v in values if v is not None]
    return sum(scored), len(scored)


def _by_case(results: list[CaseResult]) -> dict[str, list[CaseResult]]:
    grouped: dict[str, list[CaseResult]] = {}
    for r in results:
        grouped.setdefault(r.case_id, []).append(r)
    return grouped


def _counts(values: list[Optional[str]]) -> str:
    """'infra ×2, test_failure ×1' (or just 'infra' when all agree)."""
    tally: dict[str, int] = {}
    for v in values:
        tally[str(v)] = tally.get(str(v), 0) + 1
    if len(tally) == 1:
        return next(iter(tally))
    return ", ".join(f"{k} ×{n}" for k, n in sorted(tally.items(), key=lambda kv: -kv[1]))


def unstable_cases(results: list[CaseResult]) -> dict[str, list[str]]:
    """Cases whose attempts disagreed, with what flipped. Empty with one attempt per case."""
    out: dict[str, list[str]] = {}
    for case_id, runs in _by_case(results).items():
        if len(runs) < 2:
            continue
        flips = []
        for attr, label in (("category", "category"), ("culprit_sha", "culprit")):
            values = [(getattr(r, attr) or "null")[:7] if attr == "culprit_sha" else getattr(r, attr) for r in runs]
            if len(set(values)) > 1:
                flips.append(f"{label}: {_counts(values)}")
        for attr in ("key_error_ok", "fix_files_hit"):
            values = [getattr(r, attr) for r in runs if getattr(r, attr) is not None]
            if len(set(values)) > 1:
                ok, n = _rate(values)
                flips.append(f"{attr.replace('_ok', '').replace('_hit', '')}: {ok}/{n}")
        if any(r.error for r in runs) and not all(r.error for r in runs):
            flips.append("crashed on some attempts")
        if flips:
            out[case_id] = flips
    return out


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    """Scores pooled over every attempt, e.g. 7 cases × 3 runs = 21 culprit checks."""

    def metric(attr):
        ok, n = _rate([getattr(r, attr) for r in results])
        return {"ok": ok, "n": n, "pct": round(100 * ok / n, 1) if n else None}

    grouped = _by_case(results)
    return {
        "cases": len(grouped),
        "runs": len(results),
        "repeat": max((r.attempt for r in results), default=1),
        "errors": sum(1 for r in results if r.error),
        "hallucinated_shas": sum(1 for r in results if r.hallucinated_sha),
        "category": metric("category_ok"),
        "key_error": metric("key_error_ok"),
        "culprit": metric("culprit_ok"),
        "abstain": metric("abstain_ok"),
        "fix_files": metric("fix_files_hit"),
        "anchored_windows": sum(1 for r in results if r.commit_window == "built_sha"),
        "unstable_cases": sorted(unstable_cases(results)),
        "avg_seconds": round(sum(r.seconds for r in results) / len(results), 1) if results else 0,
    }


def _cell(values: list[Optional[bool]]) -> str:
    """One attempt: ✅/❌. Several: '3/3 ✅', '2/3 ⚠️', '0/3 ❌'. Not applicable: —."""
    ok, n = _rate(values)
    if n == 0:
        return "—"
    if n == 1:
        return "✅" if ok else "❌"
    icon = "✅" if ok == n else ("❌" if ok == 0 else "⚠️")
    return f"{ok}/{n} {icon}"


def _fmt_metric(m: dict) -> str:
    return f"{m['ok']}/{m['n']} ({m['pct']}%)" if m["n"] else "n/a"


def _failed(r: CaseResult) -> bool:
    return bool(r.error or r.hallucinated_sha or any(getattr(r, c) is False for c in CHECKS))


def write_report(results: list[CaseResult], out_dir: str | Path, models_used: dict[str, str]) -> Path:
    """Write latest.md (readable) and a timestamped JSON (for comparing runs)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(results)
    repeat = summary["repeat"]
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    runs_note = f"{summary['cases']} cases × {repeat} runs = {summary['runs']} runs; scores pooled over all runs" \
        if repeat > 1 else f"{summary['cases']} cases, 1 run each"

    lines = [
        f"# Eval results — {stamp}",
        "",
        "Models: " + ", ".join(f"{k}=`{v}`" for k, v in models_used.items()),
        "",
        runs_note,
        "",
        "| Metric | Score |",
        "|---|---|",
        f"| Category (analyze_logs) | {_fmt_metric(summary['category'])} |",
        f"| Key error found (analyze_logs) | {_fmt_metric(summary['key_error'])} |",
        f"| Culprit correct (correlate_commits) | {_fmt_metric(summary['culprit'])} |",
        f"| Abstained when it should (correlate_commits) | {_fmt_metric(summary['abstain'])} |",
        f"| Fix names a real fix file (propose_fix) | {_fmt_metric(summary['fix_files'])} |",
        f"| **Hallucinated SHAs** (must be 0) | **{summary['hallucinated_shas']}** |",
        f"| Crashed runs | {summary['errors']} |",
        f"| Commit window anchored to built SHA | {summary['anchored_windows']}/{summary['runs']} |",
    ]
    if repeat > 1:
        lines.append(f"| Unstable cases | {len(summary['unstable_cases'])} of {summary['cases']} |")
    lines += [
        f"| Avg seconds per run | {summary['avg_seconds']} |",
        "",
        "| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for case_id, runs in _by_case(results).items():
        first = runs[0]
        categories = _counts([r.category or "—" for r in runs])
        culprits = []
        for r in runs:
            sha = (r.culprit_sha or "null")[:7]
            if r.hallucinated_sha:
                sha = f"{(r.raw_culprit_sha or '')[:10]} (hallucinated)"
            culprits.append(sha)
        fetches = _counts([str(r.log_fetches) for r in runs])
        lines.append(
            f"| {case_id} | {first.failure_class} "
            f"| {first.expected_category} → {categories} {_cell([r.category_ok for r in runs])} "
            f"| {_cell([r.key_error_ok for r in runs])} "
            f"| {first.expected_culprit or 'null'} → {_counts(culprits)} {_cell([r.culprit_ok for r in runs])} "
            f"| {_cell([r.abstain_ok for r in runs])} | {_cell([r.fix_files_hit for r in runs])} | {fetches} |"
        )

    unstable = unstable_cases(results)
    if repeat > 1:
        lines += ["", "## Unstable cases", ""]
        if unstable:
            lines += [f"- **{cid}**: " + "; ".join(flips) for cid, flips in unstable.items()]
        else:
            lines.append("None: every case gave the same answer on every run.")

    # One run: show every case. Repeats: only failed attempts, to keep the report readable.
    detail_runs = results if repeat == 1 else [r for r in results if _failed(r)]
    lines += ["", "## Details" + (" (failed attempts only)" if repeat > 1 else ""), ""]
    if not detail_runs:
        lines.append("No failed attempts.")
    for r in detail_runs:
        title = f"### {r.case_id}" + (f" — attempt {r.attempt}" if repeat > 1 else "")
        lines += [title, ""]
        if r.error:
            lines += [f"**Error:** `{r.error}`", ""]
        lines += [
            f"- Category: {r.category} · culprit: {(r.culprit_sha or 'null')[:7]} · confidence: {r.confidence}"
            f" · commit window: {r.commit_window or '—'}",
            f"- Key error line: `{(r.key_error_line or '')[:200]}`",
            f"- Correlation reasoning: {(r.correlation_reasoning or '')[:400]}",
            f"- Root cause: {(r.root_cause or '')[:400]}",
            "",
        ]

    md_path = out_dir / "latest.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    (out_dir / f"run_{stamp}.json").write_text(
        json.dumps({"timestamp": stamp, "models": models_used, "repeat": repeat, "summary": summary,
                    "cases": [asdict(r) for r in results]}, indent=2),
        encoding="utf-8",
    )
    return md_path
