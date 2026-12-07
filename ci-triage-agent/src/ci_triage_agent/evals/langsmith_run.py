"""Run the eval as a LangSmith experiment.

    uv run --env-file .env python -m ci_triage_agent.evals.langsmith_run --name baseline --repeat 3
    uv run --env-file .env python -m ci_triage_agent.evals.langsmith_run --name oom-prompt-rule --repeat 3

Run scripts/sync_langsmith_dataset.py first (and again after changing cases).
Each run appears under Datasets > <dataset> > Experiments in LangSmith, with one
score column per check and a full trace per example. Name runs after what you
changed, so the experiment list reads as your improvement history.

The same report as evals.run is also written to evals/results/latest.md, and the
exit code is 1 on any crash or hallucinated SHA.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ci_triage_agent.evals.harness import CaseResult, GraphRun, result_from_run, run_graph, summarize, write_report
from ci_triage_agent.evals.langsmith_dataset import DEFAULT_DATASET
from ci_triage_agent.evals.schema import EvalCase, ExpectedResult

# Feedback keys shown as columns in LangSmith. Higher is better for all of them.
SCORE_KEYS = {
    "category_ok": "category",
    "key_error_ok": "key_error",
    "culprit_ok": "culprit",
    "abstain_ok": "abstain",
    "fix_files_hit": "fix_file",
}


def target(inputs: dict[str, Any]) -> dict[str, Any]:
    """What LangSmith runs per example: the real graph on the frozen fixtures."""
    fixture = SimpleNamespace(case_id=inputs["case_id"], log=inputs["build_log"],
                              commits=inputs["commits"], meta=inputs.get("meta") or {})
    run = run_graph(fixture)
    return {
        "analysis": run.state.get("analysis"),
        "correlation": run.state.get("correlation"),
        "fix": run.state.get("fix"),
        "commit_window": run.state.get("commit_window"),
        "raw_culprit_sha": run.raw_culprit_sha,
        "log_fetches": run.log_fetches,
        "seconds": run.seconds,
        "error": run.error,
    }


def score_outputs(inputs: dict, outputs: dict, reference_outputs: dict) -> CaseResult:
    """Turn one LangSmith example + target output into the harness's CaseResult."""
    case = EvalCase(
        case_id=inputs["case_id"],
        path=Path("."),
        expected=ExpectedResult.model_validate(reference_outputs),
        log=inputs["build_log"],
        commits=inputs["commits"],
        meta=inputs.get("meta") or {},
    )
    state = {k: outputs[k] for k in ("analysis", "correlation", "fix", "commit_window") if outputs.get(k)}
    run = GraphRun(state=state, raw_culprit_sha=outputs.get("raw_culprit_sha"),
                   log_fetches=outputs.get("log_fetches") or [], seconds=outputs.get("seconds") or 0.0,
                   error=outputs.get("error"))
    return result_from_run(case, run)


def feedback(result: CaseResult) -> list[dict[str, Any]]:
    """LangSmith feedback for one run. Checks that don't apply to the case are left out,
    so e.g. abstain is averaged only over cases that should abstain."""
    items = []
    for attr, key in SCORE_KEYS.items():
        value = getattr(result, attr)
        if value is None:
            continue
        comment = None
        if key == "category":
            comment = f"expected {result.expected_category}, got {result.category}"
        elif key in ("culprit", "abstain"):
            comment = f"expected {result.expected_culprit or 'null'}, got {(result.culprit_sha or 'null')[:7]}"
        items.append({"key": key, "score": int(bool(value)), "comment": comment})
    items.append({"key": "no_hallucinated_sha", "score": int(not result.hallucinated_sha),
                  "comment": f"raw answer {result.raw_culprit_sha}" if result.hallucinated_sha else None})
    if result.commit_window is not None:
        items.append({"key": "anchored_window", "score": int(result.commit_window == "built_sha"),
                      "comment": result.commit_window})
    items.append({"key": "no_crash", "score": int(not result.error), "comment": result.error})
    return items


def make_evaluator(collected: list[CaseResult]):
    """One evaluator that emits every score; also keeps results for the local report."""

    def triage_scores(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
        result = score_outputs(inputs, outputs, reference_outputs)
        result.attempt = 1 + sum(1 for r in collected if r.case_id == result.case_id)
        collected.append(result)
        return {"results": feedback(result)}

    return triage_scores


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the eval as a LangSmith experiment.")
    ap.add_argument("--name", required=True, help="experiment name prefix, e.g. baseline or oom-prompt-rule")
    ap.add_argument("--dataset", default=DEFAULT_DATASET, help=f"dataset name (default {DEFAULT_DATASET})")
    ap.add_argument("--repeat", type=int, default=1, help="runs per case (default 1)")
    ap.add_argument("--description", default=None, help="what changed in this experiment")
    ap.add_argument("--out", default="evals/results", help="local report folder (default evals/results)")
    args = ap.parse_args(argv)
    if args.repeat < 1:
        print("--repeat must be at least 1")
        return 1

    from langsmith import Client, evaluate  # imported late so --help works without credentials

    from ci_triage_agent.config import get_settings

    client = Client()
    if not client.has_dataset(dataset_name=args.dataset):
        print(f"Dataset '{args.dataset}' not found. Run: uv run --env-file .env python scripts/sync_langsmith_dataset.py")
        return 1

    s = get_settings()
    models_used = {"analyze": s.analyze_model, "correlate": s.correlate_model, "fix": s.fix_model}
    print(f"Experiment '{args.name}' on dataset '{args.dataset}' x {args.repeat} with {models_used}\n")

    collected: list[CaseResult] = []
    results = evaluate(
        target,
        data=args.dataset,
        evaluators=[make_evaluator(collected)],
        experiment_prefix=args.name,
        description=args.description,
        num_repetitions=args.repeat,
        max_concurrency=0,  # sequential: the harness patches module-level functions
        metadata={**{f"{k}_model": v for k, v in models_used.items()}, "repeat": args.repeat},
        client=client,
    )

    collected.sort(key=lambda r: (r.case_id, r.attempt))
    report = write_report(collected, args.out, models_used)
    summary = summarize(collected)

    def fmt(name):
        m = summary[name]
        return f"{m['ok']}/{m['n']}" if m["n"] else "n/a"

    print(
        f"\ncategory {fmt('category')} · key error {fmt('key_error')} · culprit {fmt('culprit')} · "
        f"abstain {fmt('abstain')} · fix file {fmt('fix_files')} · "
        f"hallucinated SHAs {summary['hallucinated_shas']} · crashes {summary['errors']}"
    )
    if summary["repeat"] > 1:
        print(f"Unstable cases: {', '.join(summary['unstable_cases']) or 'none'}")
    print(f"LangSmith experiment: {getattr(results, 'experiment_name', args.name)}")
    print(f"Local report: {report}")
    return 1 if summary["errors"] or summary["hallucinated_shas"] else 0


if __name__ == "__main__":
    sys.exit(main())
