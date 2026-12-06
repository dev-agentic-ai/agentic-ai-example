"""Run the eval harness from the command line.

    uv run python -m ci_triage_agent.evals.run                  # all reviewed cases
    uv run python -m ci_triage_agent.evals.run --case build_16  # one case
    uv run python -m ci_triage_agent.evals.run --include-unreviewed
    uv run python -m ci_triage_agent.evals.run --repeat 3       # run each case 3 times

Calls the real LLMs configured in .env (a few cents per case per run). Writes
evals/results/latest.md and a timestamped JSON. Exits 1 if any run crashed or
any SHA was hallucinated.
"""

import argparse
import sys
from pathlib import Path

from ci_triage_agent.config import get_settings
from ci_triage_agent.evals.harness import run_eval, summarize, write_report
from ci_triage_agent.evals.schema import load_case, load_cases


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Score the triage pipeline on frozen eval cases.")
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--case", action="append", help="run only this case id (repeatable)")
    ap.add_argument("--include-unreviewed", action="store_true", help="also run cases with reviewed: false")
    ap.add_argument("--repeat", type=int, default=1,
                    help="run each case N times to measure run-to-run variance (default 1)")
    ap.add_argument("--out", default="evals/results", help="report folder (default evals/results)")
    args = ap.parse_args(argv)

    root = Path(args.cases)
    if args.case:
        cases = [load_case(root / c) for c in args.case]
    else:
        cases = load_cases(root, reviewed_only=not args.include_unreviewed)
    if not cases:
        print("No cases to run. Set reviewed: true on some cases, or pass --include-unreviewed.")
        return 1

    s = get_settings()
    models_used = {"analyze": s.analyze_model, "correlate": s.correlate_model, "fix": s.fix_model}
    if args.repeat < 1:
        print("--repeat must be at least 1")
        return 1
    print(f"Running {len(cases)} case(s) x {args.repeat} with {models_used}\n")

    results = run_eval(cases, repeat=args.repeat)
    report = write_report(results, args.out, models_used)
    summary = summarize(results)

    def fmt(name):
        m = summary[name]
        return f"{m['ok']}/{m['n']}" if m["n"] else "n/a"

    print(
        f"\ncategory {fmt('category')} · key error {fmt('key_error')} · culprit {fmt('culprit')} · "
        f"abstain {fmt('abstain')} · fix file {fmt('fix_files')} · "
        f"hallucinated SHAs {summary['hallucinated_shas']} · crashes {summary['errors']}"
    )
    if summary["repeat"] > 1:
        unstable = summary["unstable_cases"]
        print(f"Unstable cases: {', '.join(unstable) if unstable else 'none'}")
    print(f"Report: {report}")
    return 1 if summary["errors"] or summary["hallucinated_shas"] else 0


if __name__ == "__main__":
    sys.exit(main())
