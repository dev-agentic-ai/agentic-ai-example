"""Full eval run against the real LLMs. Skipped unless RUN_EVALS=1.

    RUN_EVALS=1 uv run pytest tests/evals -s
    RUN_EVALS=1 RUN_EVALS_REPEAT=3 uv run pytest tests/evals -s   # each case 3 times

Runs every reviewed case once, writes evals/results/latest.md, and enforces the
hard gates. Accuracy scores are reported, not asserted, until a baseline exists.
"""

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = ROOT / "evals" / "cases"

pytestmark = pytest.mark.skipif(os.environ.get("RUN_EVALS") != "1", reason="set RUN_EVALS=1 to call real LLMs")


@pytest.fixture(scope="module")
def eval_run():
    from ci_triage_agent.config import get_settings
    from ci_triage_agent.evals.harness import run_eval, summarize, write_report
    from ci_triage_agent.evals.schema import load_cases

    cases = load_cases(CASES_DIR, reviewed_only=True)
    if not cases:
        pytest.skip("no reviewed eval cases")
    s = get_settings()
    results = run_eval(cases, repeat=int(os.environ.get("RUN_EVALS_REPEAT", "1")))
    report = write_report(results, ROOT / "evals" / "results",
                          {"analyze": s.analyze_model, "correlate": s.correlate_model, "fix": s.fix_model})
    print(f"\nEval report: {report}")
    return results, summarize(results)


def test_no_run_crashed(eval_run):
    results, _ = eval_run
    crashed = {r.case_id: r.error for r in results if r.error}
    assert not crashed, crashed


def test_no_hallucinated_shas(eval_run):
    results, _ = eval_run
    bad = {r.case_id: r.raw_culprit_sha for r in results if r.hallucinated_sha}
    assert not bad, f"correlate_commits returned SHAs outside the commit window: {bad}"
