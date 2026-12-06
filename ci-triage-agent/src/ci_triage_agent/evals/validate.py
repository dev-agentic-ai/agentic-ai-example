"""Validate every eval case and print a coverage summary.

    uv run python -m ci_triage_agent.evals.validate            # defaults to evals/cases
    uv run python -m ci_triage_agent.evals.validate path/to/cases

Exits 1 if any case is invalid, so it can run in CI.
"""

import sys
from collections import Counter
from pathlib import Path
from typing import get_args

from .schema import CaseError, FailureClass, load_case


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0] if args else "evals/cases")
    if not root.is_dir():
        print(f"No cases folder at {root}")
        return 1

    ok, bad = [], []
    for case_dir in sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")):
        try:
            ok.append(load_case(case_dir))
        except CaseError as e:
            bad.append(e)

    for case in ok:
        e = case.expected
        flag = "reviewed" if e.reviewed else "NOT reviewed"
        print(f"[ok]   {case.case_id:<20} {e.failure_class:<16} culprit={e.culprit_sha or '-':<8} {flag}")
    for e in bad:
        print(f"[fail] {e.case_id}")
        for p in e.problems:
            print(f"         - {p}")

    reviewed = [c for c in ok if c.expected.reviewed]
    counts = Counter(c.expected.failure_class for c in reviewed)
    missing = [cls for cls in get_args(FailureClass) if cls not in counts]
    print(f"\n{len(ok)} valid, {len(bad)} invalid, {len(reviewed)} reviewed (only reviewed cases are scored)")
    print("Reviewed coverage: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none"))
    if missing:
        print("No reviewed cases yet for: " + ", ".join(missing))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
