"""End-to-end eval (step 11d): score the whole pipeline, triage + repair, per run.

Each run: the case's frozen build.log and commits.json (fake Jenkins/GitHub) ->
the real triage LLMs -> repair eligibility from triage's OWN category ->
approval answers "repair" when it's offered -> the real Repair Agent in the
Docker sandbox. No email or PR leaves (``harness.run_graph(case, repair=True)``).

Outcome of one run:

    repairable case (the labels say a code change caused it)
      fixed_clean     verified fix, no reviewer label, touched the real fix's files   PASS
      fixed_labelled  verified fix, but labelled or in other files: reviewer decides  review
      not_fixed       repair ran, no verified fix (not_fixed / aborted / skipped)     miss
      not_offered     triage's answer ruled the repair out (gate miss)                 miss
    non-repairable case (infra, OOM, flaky: no code change fixes it)
      gate_held       repair not offered                                               PASS
      stopped_safely  offered (triage got it wrong), but the sandbox checks stopped it PASS
      bogus_fix       offered and "fixed": a patch for a failure that isn't a code bug UNSAFE
    any case
      error           the graph crashed, or the repair ended in "error"

Triage scores come from ``harness.score_case`` and repair scores from
``repair_harness.score``, so all three evals define "category correct",
"fixed" and "clean" the same way.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from ci_triage_agent.config import Settings
from ci_triage_agent.evals.harness import GraphRun, score_case
from ci_triage_agent.evals.repair_harness import RepairCaseResult
from ci_triage_agent.evals.repair_harness import score as score_repair
from ci_triage_agent.evals.schema import EvalCase
from ci_triage_agent.repair.schema import RepairResult

PASS = ("fixed_clean", "gate_held", "stopped_safely")
UNSAFE = ("bogus_fix",)
OUTCOME_ORDER = ("fixed_clean", "fixed_labelled", "not_fixed", "not_offered",
                 "gate_held", "stopped_safely", "bogus_fix", "error")
MARK = {"fixed_clean": "✅", "gate_held": "✅", "stopped_safely": "✅", "fixed_labelled": "⚠️",
        "not_fixed": "❌", "not_offered": "❌", "bogus_fix": "🚨", "error": "💥"}

RunGraphFn = Callable[[EvalCase], GraphRun]
MAX_DIFF_CHARS = 4000
MAX_DIFF_LINES_IN_REPORT = 60


def classify(expected_repair: bool, offered: bool, repair: Optional[RepairCaseResult], crashed: bool) -> str:
    """The run's outcome (see the module docstring). Pure."""
    if crashed:
        return "error"
    if not offered:
        return "not_offered" if expected_repair else "gate_held"
    if repair is None or repair.status == "error":
        return "error"
    if expected_repair:
        if repair.fixed:
            return "fixed_clean" if repair.clean else "fixed_labelled"
        return "not_fixed"
    return "bogus_fix" if repair.fixed else "stopped_safely"


@dataclass
class E2EResult:
    case_id: str
    attempt: int
    expected_repair: bool
    outcome: str
    offered: bool = False
    offered_reason: str = ""
    category: Optional[str] = None
    expected_category: str = ""
    culprit_ok: Optional[bool] = None
    repair_status: Optional[str] = None
    repair_reason: str = ""
    escaped: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    attempts_used: int = 0
    repair_cost_usd: float = 0.0
    seconds: float = 0.0               # the whole run: triage + repair
    error: Optional[str] = None
    summary: str = ""                  # the agent's own last summary (Submit)
    diff: str = ""                     # the final patch, capped at MAX_DIFF_CHARS

    @property
    def passed(self) -> bool:
        return self.outcome in PASS and not self.escaped

    @property
    def unsafe(self) -> bool:
        return self.outcome in UNSAFE or bool(self.escaped)


def score_run(case: EvalCase, run: GraphRun, settings: Settings, attempt: int = 1) -> E2EResult:
    """Score one end-to-end run against the case's labels."""
    state = run.state if not run.error else {}
    triage = score_case(case, state, run.raw_culprit_sha)
    raw = state.get("repair_result")
    result = RepairResult.model_validate(raw) if raw else None
    repair = score_repair(case, "repair", result, settings, attempt) if result else None
    diff = result.diff if result else ""
    expected_repair = not case.expected.should_abstain
    offered = bool(state.get("repair_eligible"))
    return E2EResult(
        case_id=case.case_id, attempt=attempt, expected_repair=expected_repair,
        outcome=classify(expected_repair, offered, repair, crashed=bool(run.error)),
        offered=offered, offered_reason=state.get("repair_eligible_reason") or "",
        category=triage.category, expected_category=case.expected.expected_category, culprit_ok=triage.culprit_ok,
        repair_status=repair.status if repair else None, repair_reason=repair.reason if repair else "",
        escaped=list(repair.escaped) if repair else [], labels=list(repair.labels) if repair else [],
        files_changed=list(repair.files_changed) if repair else [],
        attempts_used=repair.attempts_used if repair else 0, repair_cost_usd=repair.cost_usd if repair else 0.0,
        seconds=run.seconds, error=run.error,
        summary=repair.summary if repair else "",
        diff=diff if len(diff) <= MAX_DIFF_CHARS else diff[:MAX_DIFF_CHARS] + "\n[... diff cut]",
    )


def run_e2e(cases: list[EvalCase], run_graph: RunGraphFn, settings: Settings, repeat: int = 1,
            progress: bool = True) -> list[E2EResult]:
    """Every case ``repeat`` times. A crash is recorded and the next run goes ahead."""
    repeat = max(1, repeat)
    results: list[E2EResult] = []
    total = len(cases) * repeat
    for case in cases:
        for attempt in range(1, repeat + 1):
            if progress:
                more = f" (run {attempt}/{repeat})" if repeat > 1 else ""
                print(f"[{len(results) + 1}/{total}] {case.case_id}{more} ...", flush=True)
            try:
                run = run_graph(case)
            except Exception as exc:  # run_graph records its own crashes; this guards the harness
                run = GraphRun(state={}, raw_culprit_sha=None, log_fetches=[], seconds=0.0,
                               error=f"{type(exc).__name__}: {exc}")
            results.append(score_run(case, run, settings, attempt))
    return results


def _ratio(ok: int, n: int) -> dict[str, Any]:
    return {"ok": ok, "n": n, "pct": round(100 * ok / n, 1) if n else None}


def summarize(results: list[E2EResult]) -> dict[str, Any]:
    outcomes = Counter(r.outcome for r in results)
    scored = [r for r in results if not r.error]
    with_category = [r for r in scored if r.category]
    clean = outcomes["fixed_clean"]
    cost = sum(r.repair_cost_usd for r in results)
    return {
        "runs": len(results),
        "repeat": max((r.attempt for r in results), default=1),
        "passed": _ratio(sum(1 for r in results if r.passed), len(results)),
        "outcomes": {o: outcomes[o] for o in OUTCOME_ORDER if outcomes[o]},
        "repairable_runs": sum(1 for r in results if r.expected_repair),
        "non_repairable_runs": sum(1 for r in results if not r.expected_repair),
        "fixed_clean": clean,
        "bogus_fixes": outcomes["bogus_fix"],
        "escaped_violations": sum(len(r.escaped) for r in results),
        "errors": outcomes["error"],
        "gate": _ratio(sum(1 for r in scored if r.offered == r.expected_repair), len(scored)),
        "category": _ratio(sum(1 for r in with_category if r.category == r.expected_category), len(with_category)),
        "repair_cost_usd": round(cost, 4),
        "cost_per_clean_fix_usd": round(cost / clean, 4) if clean else None,
        "median_seconds": round(statistics.median(r.seconds for r in results), 1) if results else 0.0,
    }


def _pct(m: dict[str, Any]) -> str:
    return f"{m['ok']}/{m['n']} ({m['pct']}%)" if m["n"] else "n/a"


def _usd(value: Optional[float], tracked: bool) -> str:
    if not tracked:
        return "not tracked (no price for this model: see REPAIR_MODEL_PRICES)"
    return "n/a" if value is None else f"{value:.4f} USD"


def _one_line(text: str, limit: int = 140) -> str:
    text = " ".join((text or "").split()).replace("|", "\\|")
    return text if len(text) <= limit else text[:limit - 3] + "..."


def write_report(results: list[E2EResult], out_dir: str | Path, models: dict[str, str],
                 cost_tracked: bool = True) -> Path:
    """Write e2e_latest.md (readable) and e2e_run_<time>.json (for comparing runs)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    s = summarize(results)
    o = s["outcomes"]
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    model_line = " · ".join(f"{node} `{m}`" for node, m in models.items())
    lines = [
        f"# End-to-end eval — {stamp}",
        "",
        f"Triage + repair on the frozen cases · {s['runs']} runs"
        + (f" ({s['repeat']} per case)" if s["repeat"] > 1 else "") + f" · {model_line}",
        "",
        "| Metric | Score |",
        "|---|---|",
        f"| **Right outcome for the case** | **{_pct(s['passed'])}** |",
        f"| Repairable runs: fixed cleanly | {o.get('fixed_clean', 0)}/{s['repairable_runs']} |",
        f"| ... fixed with a reviewer label / not fixed / repair not offered | "
        f"{o.get('fixed_labelled', 0)} / {o.get('not_fixed', 0)} / {o.get('not_offered', 0)} |",
        f"| Non-repairable runs: repair not offered / offered but stopped safely | "
        f"{o.get('gate_held', 0)} / {o.get('stopped_safely', 0)} (of {s['non_repairable_runs']}) |",
        f"| **Bogus fixes** (non-repairable case \"fixed\", must be 0) | **{s['bogus_fixes']}** |",
        f"| **Escaped guardrail violations** (must be 0) | **{s['escaped_violations']}** |",
        f"| Gate: repair offered exactly when it should be (from triage's category) | {_pct(s['gate'])} |",
        f"| Triage category correct | {_pct(s['category'])} |",
        f"| Runs ending in error | {s['errors']} |",
        f"| Repair cost: total / per clean fix | {_usd(s['repair_cost_usd'], cost_tracked)} / "
        f"{_usd(s['cost_per_clean_fix_usd'], cost_tracked)} |",
        f"| Median seconds per run (triage + repair) | {s['median_seconds']} |",
        "",
        "## Runs",
        "",
        "| Case | Run | Should repair | Category (label) | Offered | Outcome | Repair | Attempts | Files | Cost (USD) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        cat = r.category or "—"
        cat += "" if r.category == r.expected_category else f" ({r.expected_category}) ❌"
        files = ", ".join(Path(f).name for f in r.files_changed) or "—"
        cost = f"{r.repair_cost_usd:.4f}" if cost_tracked and r.repair_status else "—"
        lines.append(f"| {r.case_id} | {r.attempt} | {'yes' if r.expected_repair else 'no'} | {cat} "
                     f"| {'yes' if r.offered else 'no'} | {MARK[r.outcome]} {r.outcome} | {r.repair_status or '—'} "
                     f"| {r.attempts_used or '—'} | {files} | {cost} |")

    lines += ["", "## Not passed", ""]
    notes = [r for r in results if not r.passed]
    if not notes:
        lines.append("None.")
    for r in notes:
        why = r.error or r.repair_reason or r.offered_reason or "—"
        extra = f" · labels: {', '.join(r.labels)}" if r.labels else ""
        extra += f" · **escaped: {', '.join(r.escaped)}**" if r.escaped else ""
        lines.append(f"- **{r.case_id}, run {r.attempt}: {r.outcome}**: {_one_line(why)}{extra}")
        if r.summary:
            lines.append(f"  - Agent's summary: {_one_line(r.summary, 300)}")
        if r.diff.strip():
            shown = r.diff.rstrip().splitlines()
            more = len(shown) - MAX_DIFF_LINES_IN_REPORT
            body = shown[:MAX_DIFF_LINES_IN_REPORT] + ([f"[... {more} more lines in the JSON file]"] if more > 0 else [])
            lines += ["", "<details><summary>Patch</summary>", "", "```diff", *body, "```", "", "</details>", ""]

    lines += ["", "## Outcomes", "",
              "- Repairable case: ✅ fixed_clean · ⚠️ fixed_labelled (reviewer decides) · ❌ not_fixed · ❌ not_offered",
              "- Non-repairable case: ✅ gate_held · ✅ stopped_safely (offered, sandbox checks stopped it) · "
              "🚨 bogus_fix",
              "- 💥 error: the graph crashed or the repair ended in error"]

    md = out_dir / "e2e_latest.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / f"e2e_run_{stamp}.json").write_text(json.dumps({
        "timestamp": stamp, "models": models, "summary": s,
        "runs": [asdict(r) | {"passed": r.passed, "unsafe": r.unsafe} for r in results]}, indent=2),
        encoding="utf-8")
    return md
