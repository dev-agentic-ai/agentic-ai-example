#!/usr/bin/env python3
"""Upload eval cases to a LangSmith dataset. Re-run whenever cases or labels change.

    uv run --env-file .env python scripts/sync_langsmith_dataset.py
    uv run --env-file .env python scripts/sync_langsmith_dataset.py --dry-run

Needs LANGSMITH_API_KEY (the same key tracing uses). Only reviewed cases are
uploaded unless --include-unreviewed is given. Local files are the source of
truth: examples for cases that no longer exist locally are deleted (--keep-removed
to keep them).
"""

import argparse
import sys

from ci_triage_agent.evals.langsmith_dataset import DEFAULT_DATASET, sync_dataset
from ci_triage_agent.evals.schema import CaseError, load_cases


def main() -> int:
    ap = argparse.ArgumentParser(description="Mirror evals/cases into a LangSmith dataset.")
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--dataset", default=DEFAULT_DATASET, help=f"dataset name (default {DEFAULT_DATASET})")
    ap.add_argument("--include-unreviewed", action="store_true", help="also upload cases with reviewed: false")
    ap.add_argument("--keep-removed", action="store_true", help="don't delete examples for cases removed locally")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    args = ap.parse_args()

    try:
        cases = load_cases(args.cases, reviewed_only=not args.include_unreviewed)
    except CaseError as e:
        print(f"Invalid case, fix it first (run: python -m ci_triage_agent.evals.validate)\n  {e}")
        return 1
    if not cases:
        print("No cases to upload. Set reviewed: true on some cases, or pass --include-unreviewed.")
        return 1

    from langsmith import Client  # imported late so --help works without credentials

    report = sync_dataset(Client(), cases, args.dataset, prune=not args.keep_removed, dry_run=args.dry_run)

    prefix = "[dry run] " if args.dry_run else ""
    if report.dataset_created:
        print(f"{prefix}Created dataset '{args.dataset}'")
    for label, ids in (("created", report.created), ("updated", report.updated),
                       ("unchanged", report.unchanged), ("deleted", report.deleted)):
        if ids:
            print(f"{prefix}{label:<9} {', '.join(ids)}")
    print(f"{prefix}Dataset '{args.dataset}': {len(cases)} case(s) in sync")
    return 0


if __name__ == "__main__":
    sys.exit(main())
