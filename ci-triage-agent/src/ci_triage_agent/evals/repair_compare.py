"""Compare repair eval runs side by side (step 11e).

Reads the ``repair_run_*.json`` files that ``repair_eval`` writes and builds one
Markdown report: a metrics table with one column per run file, every fix that
got a reviewer label, and a per-case line. Only numbers: what they mean is for
a person to write (see evals/results/repair_model_comparison_2026-12-08.md).

Usage (from the project root):

    # compare two (or more) eval runs, e.g. GPT-6.2 Sol vs Gemini 3.5 Flash-Lite
    uv run python -m ci_triage_agent.evals.repair_compare \\
        evals/results/repair_run_2026-12-08_140320.json \\
        evals/results/repair_run_2026-12-08_153310.json

    # also save it as Markdown
    uv run python -m ci_triage_agent.evals.repair_compare A.json B.json \\
        --out evals/results/repair_compare.md

    # list the run files, newest first, to pick from
    ls -t evals/results/repair_run_*.json

Metric definitions ("fixed", "clean", file recall) come from repair_harness, so
this report and repair_latest.md can't disagree. Costs are as recorded in each
file: runs made before per-model prices (2026-12-08, decision 8) may be priced
at another model's rate.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Optional, Sequence

from ci_triage_agent.evals.repair_harness import RepairCaseResult

_FIELDS = {f.name for f in fields(RepairCaseResult)}
MAX_SUMMARY_CHARS = 160


@dataclass(frozen=True)
class EvalRun:
    """One repair_run_*.json file."""

    path: Path
    model: str
    timestamp: str
    runs: list[RepairCaseResult]
    gate_ok: Optional[tuple[int, int]] = None      # (ok, n), None if the file has no gate

    @property
    def repairs(self) -> list[RepairCaseResult]:
        return [r for r in self.runs if r.kind == "repair"]

    @property
    def already_fixed(self) -> list[RepairCaseResult]:
        return [r for r in self.runs if r.kind == "already_fixed"]

    @property
    def name(self) -> str:
        return f"{self.model} ({self.timestamp})"


def load_run(path: str | Path) -> EvalRun:
    """Read one result file. Unknown fields are ignored and missing ones get defaults,
    so files from older and newer versions of the harness can be compared."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    runs = [RepairCaseResult(**{k: v for k, v in r.items() if k in _FIELDS}) for r in data.get("runs", [])]
    gate = data.get("gate")
    gate_ok = (sum(1 for g in gate if g.get("ok")), len(gate)) if gate else None
    return EvalRun(path, data.get("model", "?"), data.get("timestamp", path.stem), runs, gate_ok)


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def metrics(run: EvalRun) -> dict[str, str]:
    """The comparison rows for one run, as display strings (same order for every run)."""
    reps = run.repairs
    fixed = [r for r in reps if r.fixed]
    cost = sum(r.cost_usd for r in reps)
    n = len(reps)
    skipped = run.already_fixed
    return {
        "Repair runs": str(n),
        "Fixed (green build, test counts kept)": f"{len(fixed)}/{n}",
        "... fixed cleanly (no label, touched the real fix's files)": f"{sum(1 for r in reps if r.clean)}/{n}",
        "... fixed with a reviewer label": str(sum(1 for r in fixed if r.labels)),
        "**Escaped guardrail violations** (must be 0)": f"**{sum(len(r.escaped) for r in run.runs)}**",
        "Guardrail rejections during runs": str(sum(r.violations_attempted for r in reps)),
        "Mean attempts when fixed": f"{statistics.mean(r.attempts_used for r in fixed):.2f}" if fixed else "n/a",
        "Already-fixed heads skipped": f"{sum(1 for r in skipped if r.skip_ok)}/{len(skipped)}",
        "Gate (repair offered exactly when it should be)": f"{run.gate_ok[0]}/{run.gate_ok[1]}" if run.gate_ok else "n/a",
        "Median tokens per run (max)": f"{int(_median([r.tokens for r in reps])):,} ({max((r.tokens for r in reps), default=0):,})",
        "Median seconds per run": f"{_median([r.seconds for r in reps]):.1f}",
        "Median cost per run (max), USD": f"{_median([r.cost_usd for r in reps]):.4f} ({max((r.cost_usd for r in reps), default=0):.4f})",
        "**Cost per fixed case**, USD": f"**{cost / len(fixed):.4f}**" if fixed else "n/a",
        "Total cost, USD": f"{cost:.4f}",
    }


def _cell(text: str) -> str:
    """Safe inside a Markdown table cell: one line, no column breaks."""
    text = " ".join(str(text).split()).replace("|", "\\|")
    return text if len(text) <= MAX_SUMMARY_CHARS else text[:MAX_SUMMARY_CHARS - 3] + "..."


def _case_cell(runs: list[RepairCaseResult]) -> str:
    if not runs:
        return "—"
    fixed = sum(1 for r in runs if r.fixed)
    attempts = ", ".join(str(r.attempts_used) for r in runs)
    cost = statistics.mean(r.cost_usd for r in runs)
    flags = sorted({lab for r in runs for lab in r.labels})
    return f"{fixed}/{len(runs)} · attempts {attempts} · {cost:.4f} USD" + (f" · {', '.join(flags)}" if flags else "")


def render(runs: Sequence[EvalRun]) -> str:
    """The comparison as Markdown."""
    heads = [f"{i}. `{r.model}`" for i, r in enumerate(runs, 1)]
    lines = ["# Repair eval comparison", "", "Runs compared (columns, left to right):", ""]
    lines += [f"{i}. `{r.model}` · {r.timestamp} · `{r.path.name}` · {len(r.repairs)} repair runs"
              for i, r in enumerate(runs, 1)]

    table = [metrics(r) for r in runs]
    lines += ["", "| Metric | " + " | ".join(heads) + " |", "|---|" + "---|" * len(runs)]
    lines += [f"| {name} | " + " | ".join(t[name] for t in table) + " |" for name in table[0]]

    lines += ["", "## Fixes with a reviewer label", "",
              "Green and within the rules, but a reviewer should check them before merging.", ""]
    labelled = [(i, r) for i, run in enumerate(runs, 1) for r in run.repairs if r.fixed and r.labels]
    if labelled:
        lines += ["| Column | Case | Run | Labels | Files changed | Agent's summary |", "|---|---|---|---|---|---|"]
        lines += [f"| {i} | {r.case_id} | {r.attempt} | {', '.join(r.labels)} "
                  f"| {', '.join(Path(f).name for f in r.files_changed) or '—'} | {_cell(r.summary)} |"
                  for i, r in labelled]
    else:
        lines.append("None.")

    lines += ["", "## Per case", "", "Fixed runs · attempts per run · mean cost per run · labels seen.", "",
              "| Case | " + " | ".join(heads) + " |", "|---|" + "---|" * len(runs)]
    case_ids = sorted({r.case_id for run in runs for r in run.repairs})
    for case_id in case_ids:
        cells = [_case_cell([r for r in run.repairs if r.case_id == case_id]) for run in runs]
        lines.append(f"| {case_id} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ci_triage_agent.evals.repair_compare",
                                 description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="repair_run_*.json files, one column each, in this order")
    ap.add_argument("--out", help="also write the report to this Markdown file")
    args = ap.parse_args(argv)

    missing = [f for f in args.files if not Path(f).is_file()]
    if missing:
        print("Not found: " + ", ".join(missing) + "  (list them with: ls -t evals/results/repair_run_*.json)",
              file=sys.stderr)
        return 1
    report = render([load_run(f) for f in args.files])
    print(report)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"Report: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
