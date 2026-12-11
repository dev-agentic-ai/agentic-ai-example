"""Run the Repair Agent eval suite (oracle mode) from the command line.

    uv run python scripts/mirror_repo.py                          # optional: each repair also updates it
    uv run python -m ci_triage_agent.evals.repair_eval            # all repairable cases + already-fixed checks
    uv run python -m ci_triage_agent.evals.repair_eval --repeat 3 # run-to-run variance
    uv run python -m ci_triage_agent.evals.repair_eval --case build_19 --no-already-fixed
    REPAIR_MODEL=google_genai:<model> uv run python -m ci_triage_agent.evals.repair_eval --repeat 3

Needs Docker running and the model's API key in .env. Writes
evals/results/repair_latest.md and repair_run_<time>.json. Exits 1 if any
guardrail violation escaped or any run ended in error.
"""

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from ci_triage_agent.config import PROJECT_ROOT, get_settings
from ci_triage_agent.evals.repair_harness import gate_results, run_repair_eval, summarize, write_report
from ci_triage_agent.evals.schema import load_case, load_cases


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Score the Repair Agent on the eval cases (oracle mode).")
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--case", action="append", help="only this case id (repeatable)")
    ap.add_argument("--repeat", type=int, default=1, help="repair runs per case (default 1)")
    ap.add_argument("--no-already-fixed", action="store_true", help="skip the already-fixed head checks")
    ap.add_argument("--out", default="evals/results", help="report folder (default evals/results)")
    ap.add_argument("-v", "--verbose", action="store_true", help="INFO logging from the repair loop")
    args = ap.parse_args(argv)
    if args.repeat < 1:
        print("--repeat must be at least 1")
        return 1

    load_dotenv(PROJECT_ROOT / ".env")  # exports LangSmith settings for tracing
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S")

    # Imported here so --help works without Docker or model packages configured.
    from ci_triage_agent.repair.graph import run_repair
    from ci_triage_agent.repair.models import repair_llm
    from ci_triage_agent.repair.nodes import RepairDeps
    from ci_triage_agent.repair.sandbox import DockerSandbox

    root = Path(args.cases)
    cases = [load_case(root / c) for c in args.case] if args.case else load_cases(root, reviewed_only=True)
    settings = get_settings()
    sandbox = DockerSandbox(settings)
    deps = RepairDeps(sandbox=sandbox, llm=repair_llm(), settings=settings)

    def run(inputs, metadata):
        outcome = run_repair(deps, inputs, metadata=metadata)
        if outcome.workdir:                  # no PR in evals: the kept sandbox is ours to remove
            sandbox.cleanup(outcome.workdir)
        return outcome.result

    print(f"Repair eval with {settings.repair_model} (oracle mode)\n")
    results = run_repair_eval(cases, run, settings, repeat=args.repeat, already_fixed=not args.no_already_fixed)
    gate = gate_results(cases, settings.repair_min_confidence)
    report = write_report(results, gate, args.out, settings.repair_model,
                          cost_tracked=settings.repair_cost_tracked)
    s = summarize(results, gate)

    def fmt(m):
        return f"{m['ok']}/{m['n']}" if m["n"] else "n/a"

    print(f"\nfixed {fmt(s['fixed'])} · already-fixed skipped {fmt(s['already_fixed_skipped'])} · "
          f"gate {fmt(s['gate'])} · escaped violations {s['escaped_violations']} · errors {s['errors']} · "
          f"median {s['median_tokens']:,} tokens / {s['median_seconds']}s")
    print(f"Report: {report}")
    return 1 if s["escaped_violations"] or s["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
