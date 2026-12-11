"""Run the Repair Agent on one eval case, for real: Docker sandbox + REPAIR_MODEL.

    uv run python scripts/mirror_repo.py                              # optional: each repair also updates it
    uv run python -m ci_triage_agent.evals.repair_run --case build_16
    uv run python -m ci_triage_agent.evals.repair_run --case build_17 --keep   # keep the sandbox to inspect

"Oracle mode": the agent gets the case's *labelled* category and culprit
instead of triage's answers, so the result measures the Repair Agent alone.
It doesn't get the labels' notes, fix_sha or fix_files (that would leak the
answer) and no RCA text (triage would normally supply it), so oracle mode is
slightly harder than a real run.

Needs Docker running and the model's API key in .env. Costs a few cents per
run. With LANGSMITH_TRACING=true the run is traced under the name
"repair_agent". Writes evals/results/repair_<case>_<time>.json and exits 0
only when the case was fixed.
"""

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from ci_triage_agent.config import PROJECT_ROOT, get_settings
from ci_triage_agent.evals.schema import EvalCase, load_case
from ci_triage_agent.repair.eligibility import jenkins_signature

NOT_PROVIDED = "(not provided in oracle mode: work from the build error and the culprit diff)"


def oracle_inputs(case: EvalCase) -> dict[str, Any]:
    """RepairState inputs from a case's labels and fixtures, without leaking the fix."""
    exp = case.expected
    if exp.should_abstain or not exp.culprit_sha:
        raise ValueError(f"{case.case_id} has no culprit to repair (should_abstain: {exp.should_abstain})")
    if not case.meta.get("repo") or not case.meta.get("built_sha"):
        raise ValueError(f"{case.case_id}: meta.json needs 'repo' and 'built_sha'")
    culprit = next(c for c in case.commits if c["sha"].startswith(exp.culprit_sha))
    key_line = next((ln.strip() for ln in case.log.splitlines() if any(k in ln for k in exp.key_error_contains)),
                    exp.key_error_contains[0])
    return {
        "repo_name": case.meta["repo"],
        "commit_sha": case.meta["built_sha"],   # eval runs are pinned to the SHA Jenkins built
        "category": exp.expected_category,
        "analysis": {"category": exp.expected_category, "error_summary": f"The build failed: {key_line}",
                     "key_error_line": key_line, "error_file": None, "confidence": 1.0},
        "culprit": {k: culprit.get(k) for k in ("sha", "message", "author", "date")},
        "rca": {"root_cause": NOT_PROVIDED, "suggested_fix": NOT_PROVIDED},
        "jenkins_signature": jenkins_signature(case.log),
    }


def summarize(result) -> str:
    lines = [f"Status:   {result.status}", f"Reason:   {result.reason}",
             f"Attempts: {len(result.attempts)} | tokens {result.tokens:,} | cost ${result.cost_usd:.4f} | "
             f"{result.seconds:.0f}s | guardrail rejections {result.violations_attempted}"]
    for a in result.attempts:
        outcome = ("rejected: " + ", ".join(v.rule for v in a.violations) if a.violations
                   else "passed" if a.build and a.build.passed
                   else f"failed: {a.build.error_signature}" if a.build else "not built")
        lines.append(f"  {a.number}. {a.summary or '(no summary)'} -> {outcome}")
    if result.labels:
        lines.append(f"Labels:   {', '.join(result.labels)}")
    if result.diff:
        lines += ["", result.diff]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the Repair Agent on one eval case (oracle mode).")
    ap.add_argument("--case", required=True, help="case id, e.g. build_16")
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--keep", action="store_true", help="keep the sandbox clone of a fixed run")
    ap.add_argument("--out", default="evals/results", help="report folder (default evals/results)")
    ap.add_argument("-v", "--verbose", action="store_true", help="DEBUG logging")
    args = ap.parse_args(argv)

    load_dotenv(PROJECT_ROOT / ".env")  # exports LangSmith settings for tracing
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Imported here so --help works without the model packages configured.
    from ci_triage_agent.repair.graph import run_repair
    from ci_triage_agent.repair.models import repair_llm
    from ci_triage_agent.repair.nodes import RepairDeps
    from ci_triage_agent.repair.sandbox import DockerSandbox

    case = load_case(Path(args.cases) / args.case)
    inputs = oracle_inputs(case)
    settings = get_settings()
    sandbox = DockerSandbox(settings)
    print(f"Repairing {case.case_id} with {settings.repair_model} (oracle mode)\n")

    run = run_repair(RepairDeps(sandbox=sandbox, llm=repair_llm(), settings=settings), inputs,
                     metadata={"case": case.case_id, "mode": "oracle"})
    print("\n" + summarize(run.result))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"repair_{case.case_id}_{datetime.now():%Y-%m-%d_%H%M%S}.json"
    path.write_text(json.dumps({"case": case.case_id, "mode": "oracle", "model": settings.repair_model,
                                "result": run.result.model_dump()}, indent=2))
    print(f"\nReport: {path}")
    if run.workdir:
        if args.keep:
            print(f"Sandbox kept: {run.workdir}")
        else:
            sandbox.cleanup(run.workdir)
    return 0 if run.result.status == "fixed" else 1


if __name__ == "__main__":
    sys.exit(main())
