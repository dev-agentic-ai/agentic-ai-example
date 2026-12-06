"""Scoring harness: run the real triage graph on frozen eval cases and score each node.

What it does for every case:

1. Swaps Jenkins and GitHub for fakes that serve the case's ``build.log`` and
   ``commits.json`` (same filtering and truncation as the real tools).
2. Blocks email: ``send_rca_email`` raises if anything tries to call it.
3. Runs the graph with the REAL LLMs until ``human_approval`` pauses it, then
   resumes with "reject" so the run finishes without sending anything.
4. Scores analyze_logs, correlate_commits and propose_fix against ``expected.yaml``.

The LLMs are deliberately not faked: the point is to measure their answers.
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
        )


class FakeGitHub:
    """Serves a case's frozen commits.json in the same shape as the real tool."""

    def __init__(self, case: EvalCase):
        self.case = case
        self.calls = 0

    def get_latest_commits(self, repo_name: Optional[str] = None, branch: Optional[str] = None, count: int = 10):
        self.calls += 1
        commits = []
        for c in self.case.commits[:count]:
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


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------
@dataclass
class CaseResult:
    case_id: str
    failure_class: str
    should_abstain: bool
    # model outputs
    category: Optional[str] = None
    key_error_line: Optional[str] = None
    confidence: Optional[float] = None
    raw_culprit_sha: Optional[str] = None
    culprit_sha: Optional[str] = None
    correlation_reasoning: Optional[str] = None
    root_cause: Optional[str] = None
    log_fetches: list[int] = field(default_factory=list)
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
    )

    # analyze_logs
    if analysis:
        r.category_ok = r.category == exp.expected_category
        r.key_error_ok = _norm(exp.key_error_contains) in _norm(r.key_error_line)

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
def run_case(case: EvalCase) -> CaseResult:
    """Run the real graph on one case with Jenkins/GitHub faked and email blocked."""
    # Imported here so the fakes and scoring can be used without LangGraph loaded.
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    from ci_triage_agent.agent import models, nodes
    from ci_triage_agent.agent.graph import build_graph

    jenkins, github = FakeJenkins(case), FakeGitHub(case)
    recorder = RecordingLLM(models.correlate_llm())
    start = time.perf_counter()

    with ExitStack() as stack:
        stack.enter_context(patch.object(nodes, "get_jenkins_logs", jenkins.get_jenkins_logs))
        stack.enter_context(patch.object(nodes, "get_latest_commits", github.get_latest_commits))
        stack.enter_context(patch.object(nodes, "send_rca_email", _no_email))
        stack.enter_context(patch.object(models, "correlate_llm", lambda: recorder))

        app = build_graph(checkpointer=MemorySaver())
        config = {
            "configurable": {"thread_id": f"eval-{case.case_id}-{uuid.uuid4().hex[:8]}"},
            "run_name": f"eval:{case.case_id}",
            "tags": ["eval"],
            "metadata": {"case_id": case.case_id, "failure_class": case.expected.failure_class},
        }
        inputs = {"job_name": EVAL_JOB_NAME, "build_number": None, "repo_name": EVAL_REPO,
                  "recipient_email": None}
        try:
            app.invoke(inputs, config)
            if app.get_state(config).next == ("human_approval",):
                app.invoke(Command(resume="reject"), config)  # no human here: always reject
            state = app.get_state(config).values
            result = score_case(case, state, recorder.raw_culprit_sha)
        except Exception as exc:  # a crash is a result too; keep going with other cases
            result = score_case(case, {}, recorder.raw_culprit_sha)
            result.error = f"{type(exc).__name__}: {exc}"

    result.log_fetches = jenkins.windows
    result.seconds = round(time.perf_counter() - start, 1)
    return result


def run_eval(cases: list[EvalCase], progress: bool = True) -> list[CaseResult]:
    results = []
    for i, case in enumerate(cases, 1):
        if progress:
            print(f"[{i}/{len(cases)}] {case.case_id} ...", flush=True)
        results.append(run_case(case))
    return results


# --------------------------------------------------------------------------
# Summary and report
# --------------------------------------------------------------------------
def _rate(values: list[Optional[bool]]) -> tuple[int, int]:
    scored = [v for v in values if v is not None]
    return sum(scored), len(scored)


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    def metric(attr):
        ok, n = _rate([getattr(r, attr) for r in results])
        return {"ok": ok, "n": n, "pct": round(100 * ok / n, 1) if n else None}

    return {
        "cases": len(results),
        "errors": sum(1 for r in results if r.error),
        "hallucinated_shas": sum(1 for r in results if r.hallucinated_sha),
        "category": metric("category_ok"),
        "key_error": metric("key_error_ok"),
        "culprit": metric("culprit_ok"),
        "abstain": metric("abstain_ok"),
        "fix_files": metric("fix_files_hit"),
        "avg_seconds": round(sum(r.seconds for r in results) / len(results), 1) if results else 0,
    }


def _mark(v: Optional[bool]) -> str:
    return "—" if v is None else ("✅" if v else "❌")


def _fmt_metric(m: dict) -> str:
    return f"{m['ok']}/{m['n']} ({m['pct']}%)" if m["n"] else "n/a"


def write_report(results: list[CaseResult], out_dir: str | Path, models_used: dict[str, str]) -> Path:
    """Write latest.md (readable) and a timestamped JSON (for comparing runs)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(results)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")

    lines = [
        f"# Eval results — {stamp}",
        "",
        "Models: " + ", ".join(f"{k}=`{v}`" for k, v in models_used.items()),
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
        f"| Avg seconds per case | {summary['avg_seconds']} |",
        "",
        "| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        got_sha = (r.culprit_sha or "null")[:7]
        if r.hallucinated_sha:
            got_sha += f" (raw {r.raw_culprit_sha[:10]}, hallucinated)"
        lines.append(
            f"| {r.case_id} | {r.failure_class} | {r.expected_category} → {r.category or '—'} {_mark(r.category_ok)} "
            f"| {_mark(r.key_error_ok)} | {r.expected_culprit or 'null'} → {got_sha} {_mark(r.culprit_ok)} "
            f"| {_mark(r.abstain_ok)} | {_mark(r.fix_files_hit)} | {r.log_fetches} |"
        )

    lines += ["", "## Details", ""]
    for r in results:
        lines += [f"### {r.case_id}", ""]
        if r.error:
            lines += [f"**Error:** `{r.error}`", ""]
        lines += [
            f"- Key error line: `{(r.key_error_line or '')[:200]}`",
            f"- Confidence: {r.confidence}",
            f"- Correlation reasoning: {(r.correlation_reasoning or '')[:400]}",
            f"- Root cause: {(r.root_cause or '')[:400]}",
            "",
        ]

    md_path = out_dir / "latest.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    (out_dir / f"run_{stamp}.json").write_text(
        json.dumps({"timestamp": stamp, "models": models_used, "summary": summary,
                    "cases": [asdict(r) for r in results]}, indent=2),
        encoding="utf-8",
    )
    return md_path
