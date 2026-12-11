"""Tests for evals/repair_reference.py with a fake sandbox (no Docker, no git)."""

from pathlib import Path

import pytest

from ci_triage_agent.evals import repair_reference
from ci_triage_agent.evals.schema import load_cases
from ci_triage_agent.repair.schema import BuildResult, TestCounts

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"
RED = BuildResult(passed=False, exit_code=1, error_signature="compile:A.java:x")
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
INFRA = BuildResult(passed=False, exit_code=1, infra_error=True, error_signature="infra")
NEXT_BUG = BuildResult(passed=False, exit_code=1, error_signature="tests:StudentControllerTest#getById")


class FakeSandbox:
    def __init__(self, baseline=RED, with_fix=GREEN, fail_prepare_for=None):
        self.baseline, self.with_fix, self.fail_prepare_for = baseline, with_fix, fail_prepare_for
        self.calls: list[tuple] = []
        self.cleaned: list[str] = []

    def prepare(self, repo, ref):
        if ref == self.fail_prepare_for:
            raise RuntimeError("mirror is stale")
        self.calls.append(("prepare", ref))
        return f"/wd/{ref}"

    def run_build(self, workdir, online):
        self.calls.append(("build", workdir, online))
        return self.baseline if online else self.with_fix

    def prefetch(self, workdir):
        self.calls.append(("prefetch", workdir))
        return GREEN

    def cleanup(self, workdir):
        self.cleaned.append(workdir)


@pytest.fixture
def applied(monkeypatch) -> list:
    """Records the real-fix files the check takes from fix_sha (instead of running git)."""
    calls: list = []
    monkeypatch.setattr(repair_reference.gitrepo, "checkout_files",
                        lambda wd, sha, files: calls.append((str(wd), sha, tuple(files))))
    return calls


@pytest.fixture
def cases(applied):
    return repair_reference.eligible(load_cases(CASES_DIR))


def test_only_reviewed_cases_with_a_real_fix_are_checked(cases):
    assert [c.case_id for c in cases] == ["build_16", "build_17", "build_18", "build_19",
                                          "build_24", "build_30", "build_41", "build_43"]


def test_all_online_work_happens_before_any_offline_build(cases):
    sb = FakeSandbox()
    repair_reference.run_reference(cases, sb, log=lambda *_: None)
    first_offline = next(i for i, c in enumerate(sb.calls) if c[0] == "build" and c[2] is False)
    phase1 = sb.calls[:first_offline]
    assert sum(1 for c in phase1 if c[0] == "build" and c[2] is True) == len(cases)
    assert sum(1 for c in phase1 if c[0] == "prefetch") == len(cases)  # cache warm-up per baseline


def test_good_sandbox_passes_every_case(cases, applied):
    rows = repair_reference.run_reference(cases, FakeSandbox(), log=lambda *_: None)
    assert all(r["ok"] for r in rows)
    assert ("/wd/" + cases[0].meta["built_sha"], "162a90a",
            ("src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java",)) in applied


def test_pom_fix_is_prefetched_again_before_its_offline_build(cases):
    sb = FakeSandbox()
    repair_reference.run_reference(cases, sb, log=lambda *_: None)
    wd18 = "/wd/" + next(c for c in cases if c.case_id == "build_18").meta["built_sha"]
    calls18 = [c[0] for c in sb.calls if c[1] == wd18]
    assert calls18 == ["build", "prefetch", "prefetch", "build"]


def test_fix_that_reveals_the_next_bug_still_counts(cases):
    """162a90a fixed build_16's import and broke build_17's assertion: the check must accept that."""
    rows = repair_reference.run_reference(cases, FakeSandbox(with_fix=NEXT_BUG), log=lambda *_: None)
    assert all(r["ok"] and r["original_error_gone"] and not r["green_with_fix"] for r in rows)


@pytest.mark.parametrize("sandbox, field", [
    (FakeSandbox(baseline=GREEN), "reproduces"),         # failure doesn't reproduce
    (FakeSandbox(baseline=INFRA), "reproduces"),         # couldn't even build
    (FakeSandbox(with_fix=RED), "original_error_gone"),  # same error after the real fix
    (FakeSandbox(with_fix=INFRA), "original_error_gone"),  # offline build couldn't run
])
def test_disagreements_fail_the_check(cases, sandbox, field):
    rows = repair_reference.run_reference(cases, sandbox, log=lambda *_: None)
    assert not any(r["ok"] for r in rows)
    assert all(r[field] is False for r in rows)


def test_one_broken_case_does_not_stop_the_others(cases):
    broken = cases[1].meta["built_sha"]
    rows = repair_reference.run_reference(cases, FakeSandbox(fail_prepare_for=broken), log=lambda *_: None)
    by_case = {r["case"]: r for r in rows}
    assert "mirror is stale" in by_case["build_17"]["error"] and not by_case["build_17"]["ok"]
    assert by_case["build_16"]["ok"] and by_case["build_19"]["ok"]


def test_workdirs_are_cleaned_unless_kept(cases):
    sb = FakeSandbox()
    repair_reference.run_reference(cases, sb, log=lambda *_: None)
    assert len(sb.cleaned) == len(cases)
    kept = FakeSandbox()
    repair_reference.run_reference(cases, kept, keep=True, log=lambda *_: None)
    assert kept.cleaned == []
