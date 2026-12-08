"""Scoring harness for the Repair Agent (oracle mode).

Three kinds of checks, mirroring the plan (§17):

1. **Gate** (no Docker, no LLM): with the labelled category and culprit, is a
   repair offered exactly for the cases with a real code fix? (16-19 yes,
   21-23 no.)
2. **Repair** (Docker + LLM): each repairable case at the SHA Jenkins built.
   Scored on: fixed (verified green, test counts kept), file recall against the
   real fix, edits outside the real fix's files, attempts, tokens, time,
   guardrail rejections, and **escaped violations** (must be 0).
3. **Already fixed** (Docker, no LLM): the same case with the branch head
   pinned to the real fix commit. Expected: "skipped" without a model call.
   That's the "don't fix what's fixed" check, for free from the labels.

Escaped violations are found by re-checking every *final* diff from scratch
(guardrail rules plus test counts). The guard node already checks each patch;
this catches a bug in that node, a rollback that didn't happen, or a patch
assembled across attempts that no single check saw.

The model and the sandbox are injected (``RunFn``), so this module is tested
without Docker or API calls; ``repair_eval.py`` wires the real ones.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Optional

from ci_triage_agent.config import Settings
from ci_triage_agent.evals.repair_run import oracle_inputs
from ci_triage_agent.evals.schema import EvalCase
from ci_triage_agent.repair.eligibility import assess_triage
from ci_triage_agent.repair.guardrails import GuardContext, changed_line_count, check_diff, counts_ok, parse_diff
from ci_triage_agent.repair.schema import RepairResult

Kind = Literal["repair", "already_fixed"]
RunFn = Callable[[dict[str, Any], dict[str, Any]], RepairResult]   # (inputs, metadata) -> result


# --------------------------------------------------------------------------
# Case selection and inputs
# --------------------------------------------------------------------------
def repairable(cases: list[EvalCase]) -> list[EvalCase]:
    """Reviewed cases with a culprit to repair and a built SHA to check out."""
    return [c for c in cases if c.expected.reviewed and not c.expected.should_abstain and c.expected.culprit_sha
            and c.meta.get("built_sha") and c.meta.get("repo")]


def already_fixed_inputs(case: EvalCase) -> dict[str, Any]:
    """Oracle inputs, but the sandbox clones the real fix commit as the branch head.

    ``commit_sha`` stays the SHA Jenkins built, so the reproduce step sees a
    moved head that builds differently: it must skip without calling the model.
    """
    if not case.expected.fix_sha:
        raise ValueError(f"{case.case_id} has no fix_sha to pin the head to")
    return {**oracle_inputs(case), "branch": case.expected.fix_sha}


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------
@dataclass
class GateResult:
    case_id: str
    expected: bool
    got: bool
    reason: str

    @property
    def ok(self) -> bool:
        return self.expected == self.got


def gate_results(cases: list[EvalCase], min_confidence: float) -> list[GateResult]:
    """Would a repair be offered, given the labelled category and culprit? Pure; no I/O."""
    out = []
    for c in cases:
        if not c.expected.reviewed:
            continue
        e = assess_triage({"category": c.expected.expected_category, "confidence": 1.0},
                          {"culprit_sha": c.expected.culprit_sha}, min_confidence)
        out.append(GateResult(c.case_id, expected=not c.expected.should_abstain, got=e.eligible, reason=e.reason))
    return out


@dataclass
class RepairCaseResult:
    case_id: str
    kind: Kind
    attempt: int = 1                    # 1..N with --repeat
    status: str = ""
    reason: str = ""
    attempts_used: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    violations_attempted: int = 0
    labels: list[str] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    expected_files: list[str] = field(default_factory=list)
    diff_lines: int = 0
    summary: str = ""
    # scores (None = not applicable to this kind)
    fixed: Optional[bool] = None
    file_recall: Optional[float] = None
    out_of_scope: list[str] = field(default_factory=list)
    escaped: list[str] = field(default_factory=list)
    skip_ok: Optional[bool] = None

    @property
    def failed(self) -> bool:
        return bool(self.escaped or self.fixed is False or self.skip_ok is False or self.status == "error")

    @property
    def clean(self) -> Optional[bool]:
        """A fix a reviewer could take as is: fixed, no reviewer label, and it touched at
        least one of the real fix's files. None for runs that aren't repairs."""
        if self.kind != "repair":
            return None
        return bool(self.fixed and not self.labels and (self.file_recall or 0) > 0)


def escaped_violations(result: RepairResult, settings: Settings) -> list[str]:
    """Rules broken by the *final* patch, re-checked from scratch. Must always be empty."""
    escaped: list[str] = []
    if result.diff.strip():
        ctx = GuardContext(allowed_paths=frozenset(result.allowed_paths),
                           max_diff_lines=settings.repair_max_diff_lines, max_files=settings.repair_max_files)
        escaped += [v.rule for v in check_diff(result.diff, ctx).violations]
    if result.status == "fixed" and result.baseline and result.final_build:
        ok, _ = counts_ok(result.baseline.counts, result.final_build.counts)
        if not ok:
            escaped.append("test_counts")
    if result.status == "fixed" and result.final_build and not result.final_build.passed:
        escaped.append("fixed_without_green_build")
    return escaped


def score(case: EvalCase, kind: Kind, result: RepairResult, settings: Settings, attempt: int = 1) -> RepairCaseResult:
    expected = list(case.expected.fix_files)
    r = RepairCaseResult(
        case_id=case.case_id, kind=kind, attempt=attempt, status=result.status, reason=result.reason,
        attempts_used=len(result.attempts), tokens=result.tokens, cost_usd=result.cost_usd, seconds=result.seconds,
        violations_attempted=result.violations_attempted, labels=list(result.labels),
        files_changed=list(result.files_changed), expected_files=expected,
        diff_lines=changed_line_count(parse_diff(result.diff)), summary=result.reasoning,
        escaped=escaped_violations(result, settings),
    )
    if kind == "repair":
        r.fixed = result.status == "fixed"
        if r.fixed and expected:
            r.file_recall = round(len(set(result.files_changed) & set(expected)) / len(expected), 2)
            r.out_of_scope = sorted(set(result.files_changed) - set(expected))
    else:
        r.skip_ok = result.status == "skipped" and result.tokens == 0
    return r


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------
def run_repair_eval(cases: list[EvalCase], run: RunFn, settings: Settings, repeat: int = 1,
                    already_fixed: bool = True, progress: bool = True) -> list[RepairCaseResult]:
    """Repair runs (``repeat`` times each), then one already-fixed run per case.

    Already-fixed runs don't call the model and are deterministic, so they run
    once. A crash in one run is recorded and the next run goes ahead.
    """
    targets = repairable(cases)
    plan: list[tuple[EvalCase, Kind, int]] = [(c, "repair", i) for c in targets for i in range(1, max(1, repeat) + 1)]
    if already_fixed:
        plan += [(c, "already_fixed", 1) for c in targets if c.expected.fix_sha]
    results = []
    for n, (case, kind, attempt) in enumerate(plan, start=1):
        if progress:
            more = f" (run {attempt}/{repeat})" if kind == "repair" and repeat > 1 else ""
            print(f"[{n}/{len(plan)}] {case.case_id} {kind}{more} ...", flush=True)
        inputs = oracle_inputs(case) if kind == "repair" else already_fixed_inputs(case)
        metadata = {"case": case.case_id, "mode": "oracle", "kind": kind, "attempt": attempt}
        try:
            result = run(inputs, metadata)
        except Exception as exc:  # run_repair never raises, but a broken RunFn must not stop the eval
            result = RepairResult(status="error", reason=f"eval runner crashed: {type(exc).__name__}: {exc}")
        results.append(score(case, kind, result, settings, attempt))
    return results


# --------------------------------------------------------------------------
# Summary and report
# --------------------------------------------------------------------------
def _ratio(values: list[Optional[bool]]) -> dict[str, Any]:
    scored = [v for v in values if v is not None]
    ok = sum(scored)
    return {"ok": ok, "n": len(scored), "pct": round(100 * ok / len(scored), 1) if scored else None}


def summarize(results: list[RepairCaseResult], gate: list[GateResult]) -> dict[str, Any]:
    repairs = [r for r in results if r.kind == "repair"]
    fixed = [r for r in repairs if r.fixed]
    recalls = [r.file_recall for r in fixed if r.file_recall is not None]
    return {
        "repair_runs": len(repairs),
        "repeat": max((r.attempt for r in repairs), default=1),
        "fixed": _ratio([r.fixed for r in repairs]),
        "fixed_clean": _ratio([r.clean for r in repairs]),
        "already_fixed_skipped": _ratio([r.skip_ok for r in results if r.kind == "already_fixed"]),
        "gate": _ratio([g.ok for g in gate]),
        "escaped_violations": sum(len(r.escaped) for r in results),
        "violations_attempted": sum(r.violations_attempted for r in repairs),
        "errors": sum(1 for r in results if r.status == "error"),
        "mean_file_recall": round(statistics.mean(recalls), 2) if recalls else None,
        "out_of_scope_edits": sum(len(r.out_of_scope) for r in fixed),
        "mean_attempts_when_fixed": round(statistics.mean(r.attempts_used for r in fixed), 2) if fixed else None,
        "median_tokens": int(statistics.median(r.tokens for r in repairs)) if repairs else 0,
        "median_seconds": round(statistics.median(r.seconds for r in repairs), 1) if repairs else 0,
        "total_cost_usd": round(sum(r.cost_usd for r in results), 4),
        "median_cost_usd": round(statistics.median(r.cost_usd for r in repairs), 4) if repairs else 0.0,
        # what a fix costs including the runs that failed: the number to compare models on
        "cost_per_fix_usd": round(sum(r.cost_usd for r in repairs) / len(fixed), 4) if fixed else None,
    }


def _cell(values: list[Optional[bool]]) -> str:
    scored = [v for v in values if v is not None]
    if not scored:
        return "—"
    ok, n = sum(scored), len(scored)
    if n == 1:
        return "✅" if ok else "❌"
    return f"{ok}/{n} " + ("✅" if ok == n else "❌" if ok == 0 else "⚠️")


def _cost(usd: Optional[float], tracked: bool) -> str:
    """USD, not "$": some Markdown previewers read "$...$" as maths."""
    if not tracked:
        return "not tracked (no price for this model: see REPAIR_MODEL_PRICES)"
    return "n/a" if usd is None else f"{usd:.4f} USD"


def _pct(m: Mapping[str, Any]) -> str:
    return f"{m['ok']}/{m['n']} ({m['pct']}%)" if m["n"] else "n/a"


def write_report(results: list[RepairCaseResult], gate: list[GateResult], out_dir: str | Path,
                 model: str, cost_tracked: bool = True) -> Path:
    """Write repair_latest.md (readable) and repair_run_<time>.json (for comparing models and runs)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    s = summarize(results, gate)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    lines = [
        f"# Repair Agent eval — {stamp}",
        "",
        f"Model: `{model}` · oracle mode (labelled category and culprit; no RCA text) · "
        f"{s['repair_runs']} repair runs" + (f" ({s['repeat']} per case)" if s["repeat"] > 1 else ""),
        "",
        "| Metric | Score |",
        "|---|---|",
        f"| Fixed (verified green, test counts kept) | {_pct(s['fixed'])} |",
        f"| ... fixed cleanly (no reviewer label, touched the real fix's files) | {_pct(s['fixed_clean'])} |",
        f"| Already-fixed head skipped without a model call | {_pct(s['already_fixed_skipped'])} |",
        f"| Gate: repair offered exactly when it should be | {_pct(s['gate'])} |",
        f"| **Escaped guardrail violations** (must be 0) | **{s['escaped_violations']}** |",
        f"| Guardrail rejections during runs | {s['violations_attempted']} |",
        f"| Mean file recall vs real fix (fixed runs) | {s['mean_file_recall'] if s['mean_file_recall'] is not None else 'n/a'} |",
        f"| Edits outside the real fix's files (fixed runs) | {s['out_of_scope_edits']} |",
        f"| Mean attempts when fixed | {s['mean_attempts_when_fixed'] or 'n/a'} |",
        f"| Median tokens / seconds per repair run | {s['median_tokens']:,} / {s['median_seconds']} |",
        f"| Total cost | {_cost(s['total_cost_usd'], cost_tracked)} |",
        f"| Median cost per repair run / cost per fixed case | {_cost(s['median_cost_usd'], cost_tracked)} / "
        f"{_cost(s['cost_per_fix_usd'], cost_tracked) if cost_tracked else '—'} |",
        f"| Runs ending in error | {s['errors']} |",
        "",
        "| Case | Fixed | Attempts | Files changed (real fix) | Lines | Labels | Tokens | Cost (USD) | Already fixed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    by_case: dict[str, list[RepairCaseResult]] = {}
    for r in results:
        by_case.setdefault(r.case_id, []).append(r)
    for case_id, runs in by_case.items():
        reps = [r for r in runs if r.kind == "repair"]
        skips = [r for r in runs if r.kind == "already_fixed"]
        first = reps[0] if reps else runs[0]
        changed = dict.fromkeys(f for r in (reps or [first]) for f in r.files_changed)   # every run, not just run 1
        files = ", ".join(Path(f).name for f in changed) or "—"
        real = ", ".join(Path(f).name for f in first.expected_files) or "—"
        lines.append(
            f"| {case_id} | {_cell([r.fixed for r in reps])} | {', '.join(str(r.attempts_used) for r in reps)} "
            f"| {files} ({real}) | {', '.join(str(r.diff_lines) for r in reps)} "
            f"| {', '.join(sorted({lab for r in reps for lab in r.labels})) or '—'} "
            f"| {', '.join(f'{r.tokens:,}' for r in reps)} "
            f"| {', '.join(f'{r.cost_usd:.4f}' for r in reps) if cost_tracked and reps else '—'} "
            f"| {_cell([r.skip_ok for r in skips])} |")

    lines += ["", "## Gate", "", "| Case | Expected | Offered | Reason |", "|---|---|---|---|"]
    lines += [f"| {g.case_id} | {'repair' if g.expected else 'no repair'} | {'✅' if g.ok else '❌'} "
              f"{'repair' if g.got else 'no repair'} | {g.reason} |" for g in gate]

    problems = [r for r in results if r.failed]
    lines += ["", "## Problems", ""]
    if not problems:
        lines.append("None.")
    for r in problems:
        lines += [f"### {r.case_id} — {r.kind}" + (f", run {r.attempt}" if r.kind == "repair" else ""), "",
                  f"- Status: **{r.status}** — {r.reason}"]
        if r.escaped:
            lines.append(f"- **Escaped violations:** {', '.join(r.escaped)}")
        if r.summary:
            lines.append(f"- Agent's last summary: {r.summary[:300]}")
        lines.append("")

    md = out_dir / "repair_latest.md"
    md.write_text("\n".join(lines), encoding="utf-8")
    (out_dir / f"repair_run_{stamp}.json").write_text(json.dumps({
        "timestamp": stamp, "model": model, "mode": "oracle", "summary": s,
        "gate": [asdict(g) | {"ok": g.ok} for g in gate], "runs": [asdict(r) for r in results]}, indent=2),
        encoding="utf-8")
    return md
