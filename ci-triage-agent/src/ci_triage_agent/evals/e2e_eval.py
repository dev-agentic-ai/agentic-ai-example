"""End-to-end eval (step 11d): triage + repair on the frozen cases, scored per run.

    # all reviewed cases; Repair Agent model from .env (REPAIR_MODEL)
    uv run python -m ci_triage_agent.evals.e2e_eval --repeat 3

    # Gemini as the Repair Agent (triage keeps ANALYZE_MODEL / CORRELATE_MODEL / FIX_MODEL)
    REPAIR_MODEL=google_genai:gemini-3.5-flash-lite uv run python -m ci_triage_agent.evals.e2e_eval --repeat 3

    # catch build_22's category flip (OOM + flaky test in one log)
    REPAIR_MODEL=google_genai:gemini-3.5-flash-lite uv run python -m ci_triage_agent.evals.e2e_eval \\
        --case build_22 --repeat 5

    # compare with the triage-only and repair-only evals
    uv run python -m ci_triage_agent.evals.run --repeat 3
    uv run python -m ci_triage_agent.evals.repair_eval --repeat 3

Needs Docker running and the LLM keys in .env. Nothing leaves: Jenkins and GitHub
are faked from the frozen case files, the email is captured, no PR is opened.
Each repair updates the local mirror first (REPAIR_MIRROR_SYNC), but runs are
pinned to the case's built SHA, so results don't depend on new pushes.

Writes evals/results/e2e_latest.md and e2e_run_<time>.json. Exits 1 if a
non-repairable case got a "fix", a guardrail violation escaped, or a run errored.
"""

import argparse
import logging
import sys
from functools import partial
from pathlib import Path

from dotenv import load_dotenv

from ci_triage_agent.config import PROJECT_ROOT, get_settings
from ci_triage_agent.evals.e2e_harness import run_e2e, summarize, write_report
from ci_triage_agent.evals.schema import load_case, load_cases


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ci_triage_agent.evals.e2e_eval", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--case", action="append", help="only this case id (repeatable)")
    ap.add_argument("--repeat", type=int, default=1, help="runs per case (default 1)")
    ap.add_argument("--out", default="evals/results", help="report folder (default evals/results)")
    ap.add_argument("-v", "--verbose", action="store_true", help="INFO logging from the graph and the repair loop")
    args = ap.parse_args(argv)
    if args.repeat < 1:
        print("--repeat must be at least 1")
        return 1

    load_dotenv(PROJECT_ROOT / ".env")  # exports LangSmith settings for tracing
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S")

    # Imported here so --help works without LangGraph, Docker or model keys.
    from ci_triage_agent.evals.harness import run_graph

    root = Path(args.cases)
    cases = [load_case(root / c) for c in args.case] if args.case else load_cases(root, reviewed_only=True)
    settings = get_settings()
    models = {"repair": settings.repair_model, "analyze": settings.analyze_model,
              "correlate": settings.correlate_model, "fix": settings.fix_model}
    print(f"End-to-end eval: {len(cases)} cases × {args.repeat} · repair model {settings.repair_model}\n")

    results = run_e2e(cases, partial(run_graph, repair=True), settings, repeat=args.repeat)
    report = write_report(results, args.out, models, cost_tracked=settings.repair_cost_tracked)
    s = summarize(results)
    o = s["outcomes"]
    print(f"\nright outcome {s['passed']['ok']}/{s['passed']['n']} · fixed cleanly {o.get('fixed_clean', 0)}"
          f"/{s['repairable_runs']} · bogus fixes {s['bogus_fixes']} · escaped violations {s['escaped_violations']}"
          f" · gate {s['gate']['ok']}/{s['gate']['n']} · errors {s['errors']}")
    print(f"Report: {report}")
    return 1 if s["bogus_fixes"] or s["escaped_violations"] or s["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
