"""Reference check: prove the repair sandbox judges builds correctly.

Before any Repair Agent score means anything, the sandbox must agree with
Jenkins and with the real fixes. For every reviewed case that has a real fix:

1. Clone the mirror at the SHA Jenkins built and build it ONLINE.
   It must fail (the failure reproduces). Then warm the Maven cache with
   ``dependency:go-offline`` on the same, unpatched code: a build that fails
   early never downloads the plugins of later phases (e.g. maven-jar-plugin).
2. Take the files of the real fix commit (``fix_sha`` / ``fix_files`` from
   expected.yaml) and build OFFLINE, the way patched code will be built.
   The original error must be gone. If pom.xml changed, dependencies are
   prefetched first.

"Original error gone", not "green": a real fix commit can also introduce the
next failure (LABELING.md edge case 3; e.g. 162a90a fixed build_16's import
and broke build_17's assertion). Whether the build is fully green is reported
too. The Repair Agent itself is held to green.

All baselines run before any fix, so every online download happens before
the first offline build.

    uv run python scripts/mirror_repo.py                       # optional: each repair also updates it
    uv run python -m ci_triage_agent.evals.repair_reference    # all reviewed cases with a fix
    uv run python -m ci_triage_agent.evals.repair_reference --case build_16 --keep

Needs Docker running. Writes evals/results/repair_reference_<time>.json and
exits 1 if any case fails a check.
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from ci_triage_agent.evals.schema import EvalCase, load_case, load_cases
from ci_triage_agent.repair import gitrepo
from ci_triage_agent.repair.sandbox import DockerSandbox, Sandbox
from ci_triage_agent.repair.schema import BuildResult


def eligible(cases: list[EvalCase]) -> list[EvalCase]:
    """Cases with a real fix to replay: reviewed, not abstain, fix_sha set, built SHA known."""
    return [c for c in cases
            if c.expected.reviewed and not c.expected.should_abstain and c.expected.fix_sha
            and c.meta.get("built_sha") and c.meta.get("repo")]


def _summary(b: Optional[BuildResult]) -> dict:
    if b is None:
        return {}
    return {"passed": b.passed, "infra_error": b.infra_error, "signature": b.error_signature,
            "tests_run": b.counts.run, "failed": b.counts.failed, "seconds": b.seconds,
            "excerpt": b.error_excerpt[:500]}


def run_reference(cases: list[EvalCase], sandbox: Sandbox, keep: bool = False,
                  log=print) -> list[dict]:
    rows: dict[str, dict] = {}
    workdirs: dict[str, str] = {}
    try:
        log("Phase 1/2: baselines at the built SHA (online)")
        for case in cases:
            row = rows[case.case_id] = {"case": case.case_id, "built_sha": case.meta["built_sha"][:7],
                                        "fix_sha": case.expected.fix_sha, "fix_files": case.expected.fix_files}
            try:
                wd = workdirs[case.case_id] = sandbox.prepare(case.meta["repo"], case.meta["built_sha"])
                base = sandbox.run_build(wd, online=True)
                row["baseline"] = _summary(base)
                row["reproduces"] = not base.passed and not base.infra_error
                log(f"  {case.case_id}: baseline {'FAILS (good)' if row['reproduces'] else _why(base)}")
                warm = sandbox.prefetch(wd)  # unpatched, human-written code only
                row["warm_cache"] = _summary(warm)
                if not warm.passed:
                    log(f"  {case.case_id}: cache warm-up failed: {warm.error_signature}")
            except Exception as exc:  # one broken case must not hide the others
                row["error"] = f"{type(exc).__name__}: {exc}"
                log(f"  {case.case_id}: ERROR {row['error']}")

        log("Phase 2/2: real fix applied (offline)")
        for case in cases:
            row, wd = rows[case.case_id], workdirs.get(case.case_id)
            if not wd or "error" in row:
                continue
            try:
                gitrepo.checkout_files(Path(wd), case.expected.fix_sha, case.expected.fix_files)
                if "pom.xml" in case.expected.fix_files:
                    pre = sandbox.prefetch(wd)
                    row["prefetch"] = _summary(pre)
                after = sandbox.run_build(wd, online=False)
                row["with_fix"] = _summary(after)
                baseline_sig = row["baseline"]["signature"]
                row["original_error_gone"] = not after.infra_error and after.error_signature != baseline_sig
                row["green_with_fix"] = after.passed
                log(f"  {case.case_id}: with real fix {_after(after, baseline_sig)}")
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
                log(f"  {case.case_id}: ERROR {row['error']}")
    finally:
        if not keep:
            for wd in workdirs.values():
                sandbox.cleanup(wd)
        elif workdirs:
            log("Kept workdirs: " + ", ".join(workdirs.values()))

    for row in rows.values():
        row["ok"] = bool(row.get("reproduces") and row.get("original_error_gone") and "error" not in row)
    return list(rows.values())


def _after(b: BuildResult, baseline_sig: str) -> str:
    if b.passed:
        return "PASSES (good)"
    if b.infra_error:
        return _why(b)
    if b.error_signature == baseline_sig:
        return f"STILL FAILS the same way: {b.error_signature}"
    return f"original error gone (good); next failure: {b.error_signature}"


def _why(b: BuildResult) -> str:
    if b.passed:
        return "PASSES (unexpected)"
    if b.infra_error:
        return f"INFRA ERROR ({b.error_excerpt.splitlines()[0] if b.error_excerpt else b.error_signature})"
    return f"FAILS (unexpected): {b.error_signature}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check the repair sandbox against the real fixes.")
    ap.add_argument("--cases", default="evals/cases", help="cases folder (default evals/cases)")
    ap.add_argument("--case", action="append", help="only this case id (repeatable)")
    ap.add_argument("--keep", action="store_true", help="keep the temp clones for inspection")
    ap.add_argument("--out", default="evals/results", help="report folder (default evals/results)")
    args = ap.parse_args(argv)

    root = Path(args.cases)
    loaded = [load_case(root / c) for c in args.case] if args.case else load_cases(root)
    cases = eligible(loaded)
    if not cases:
        print("No cases with a reviewed real fix (fix_sha) and a built_sha in meta.json.")
        return 1

    started = time.monotonic()
    rows = run_reference(cases, DockerSandbox(), keep=args.keep)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"repair_reference_{datetime.now():%Y-%m-%d_%H%M%S}.json"
    path.write_text(json.dumps({"seconds": round(time.monotonic() - started, 1), "cases": rows}, indent=2))

    print(f"\n{'case':<10} {'reproduces':<11} {'error gone':<11} {'green':<6} ok")
    for r in rows:
        print(f"{r['case']:<10} {str(r.get('reproduces', '-')):<11} {str(r.get('original_error_gone', '-')):<11} "
              f"{str(r.get('green_with_fix', '-')):<6} {'yes' if r['ok'] else 'NO'}")
    print(f"\nReport: {path}")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
