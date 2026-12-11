"""Tests for repair/eligibility.py: the pre-approval check and the reproduce decision."""

from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.errors import JenkinsError
from ci_triage_agent.evals.schema import load_cases
from ci_triage_agent.repair.eligibility import (
    REPAIRABLE_CATEGORIES,
    assess_triage,
    check_repair_eligible,
    jenkins_signature,
    judge_reproduction,
)
from ci_triage_agent.repair.schema import BuildResult, TestCounts

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"
SETTINGS = Settings(_env_file=None)
GOOD = {"category": "test_failure", "confidence": 0.9}
CULPRIT = {"culprit_sha": "162a90a"}


def state(**overrides):
    return {"job_name": "Student-APP-CI", "build_number": 17, "branch": "eval/test-01",
            "analysis": GOOD, "correlation": CULPRIT, **overrides}


def never_called(*args):
    raise AssertionError("Jenkins must not be asked when triage already rules the repair out")


# ---------- triage checks ----------

def test_gate_matches_the_labels_of_all_reviewed_cases():
    """Labelled culprit + category -> eligible exactly for the cases with a real code fix."""
    decisions = {}
    for case in load_cases(CASES_DIR, reviewed_only=True):
        exp = case.expected
        analysis = {"category": exp.expected_category, "confidence": 0.9}
        decisions[case.case_id] = assess_triage(analysis, {"culprit_sha": exp.culprit_sha}, 0.7).eligible
    assert decisions == {"build_16": True, "build_17": True, "build_18": True, "build_19": True,
                         "build_21": False, "build_22": False, "build_23": False,
                         "build_24": True, "build_30": True, "build_41": True, "build_43": True}


@pytest.mark.parametrize("analysis, correlation, reason", [
    (None, CULPRIT, "no failure analysis"),
    ({"category": "infra", "confidence": 0.9}, CULPRIT, "isn't caused by a code change"),
    ({"category": "flaky", "confidence": 0.9}, CULPRIT, "isn't caused by a code change"),
    (GOOD, {"culprit_sha": None}, "no culprit commit"),
    (GOOD, None, "no culprit commit"),
    ({"category": "test_failure", "confidence": 0.55}, CULPRIT, "confidence 55% is below 70%"),
])
def test_triage_reasons(analysis, correlation, reason):
    result = assess_triage(analysis, correlation, 0.7)
    assert not result.eligible and reason in result.reason


def test_repairable_categories_are_a_subset_of_log_analysis_categories():
    from ci_triage_agent.evals.schema import CLASS_TO_CATEGORY
    assert REPAIRABLE_CATEGORIES <= set(CLASS_TO_CATEGORY.values())


# ---------- the later-green-build check ----------

def test_eligible_when_no_later_green_build():
    calls = []
    result = check_repair_eligible(state(), settings=SETTINGS,
                                   find_later_green=lambda *a: calls.append(a) or None)
    assert result.eligible and calls == [("Student-APP-CI", 17, "eval/test-01")]


def test_later_green_build_on_the_branch_means_already_fixed():
    result = check_repair_eligible(state(), settings=SETTINGS, find_later_green=lambda *a: 20)
    assert not result.eligible and result.later_green_build == 20
    assert result.reason == "build #20 on eval/test-01 already passed"


def test_jenkins_is_not_asked_when_triage_rules_it_out():
    result = check_repair_eligible(state(analysis={"category": "infra", "confidence": 1.0}),
                                   settings=SETTINGS, find_later_green=never_called)
    assert not result.eligible


def test_jenkins_failure_keeps_the_repair_eligible():
    def down(*args):
        raise JenkinsError("Could not reach Jenkins server: timeout")
    result = check_repair_eligible(state(), settings=SETTINGS, find_later_green=down)
    assert result.eligible and "couldn't check" in result.reason


def test_missing_build_number_skips_the_jenkins_check():
    result = check_repair_eligible(state(build_number=None), settings=SETTINGS, find_later_green=never_called)
    assert result.eligible


def test_min_confidence_comes_from_settings(monkeypatch):
    monkeypatch.setenv("REPAIR_MIN_CONFIDENCE", "0.95")
    strict = Settings(_env_file=None)
    result = check_repair_eligible(state(), settings=strict, find_later_green=lambda *a: None)
    assert not result.eligible and "below 95%" in result.reason


def test_as_dict_is_plain_data_for_the_interrupt_payload():
    assert check_repair_eligible(state(), settings=SETTINGS, find_later_green=lambda *a: None).as_dict() == \
        {"eligible": True, "reason": "eligible", "later_green_build": None}


# ---------- Jenkins log signatures match the sandbox's (step 2 reference run) ----------

@pytest.mark.parametrize("case_id, sandbox_signature", [
    ("build_16", "compile:StudentControllerTest.java:cannot find symbol"),
    ("build_17", "tests:StudentControllerTest#getById"),
    ("build_18", "dependency:org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99"),
    ("build_19", "tests:StudentAppApplicationTests#contextLoads"),
    # round 2 (cases A-D), from the 2026-12-08 reference run
    ("build_24", "tests:OOMTest#shouldSimulateOutOfMemory,StudentAppApplicationTests#contextLoads,"
                 "StudentControllerTest#getAll,StudentControllerTest#getById"),   # context fails for every test
    ("build_30", "compile:StudentServiceImpl.java:cannot find symbol"),
    ("build_41", "tests:StudentServiceImplTest#searchByNameIgnoresCase"),
    ("build_43", "tests:StudentControllerTest#getAll"),
])
def test_jenkins_signature_equals_the_sandbox_baseline(case_id, sandbox_signature):
    log = (CASES_DIR / case_id / "build.log").read_text(encoding="utf-8")
    assert jenkins_signature(log) == sandbox_signature


# ---------- what the clean head build means ----------

BUILT = "162a90ab59c722e273c0952b14ad21a37e9d9918"
MOVED = "1a9af10e1502a88a378cac7314c03245bbe154bd"
SIG = "tests:StudentControllerTest#getById"
RED = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1), error_signature=SIG)
OTHER = BuildResult(passed=False, exit_code=1, error_signature="dependency:x:y:jar:1")
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
INFRA = BuildResult(passed=False, exit_code=125, infra_error=True, error_signature="infra",
                    error_excerpt="docker: Error response from daemon")


@pytest.mark.parametrize("head, build, jenkins_sig, proceed, status, reason", [
    (BUILT, RED, SIG, True, None, "reproduced at 162a90a"),
    (MOVED, RED, SIG, True, None, "reproduced at branch head 1a9af10"),
    (BUILT, GREEN, SIG, False, "skipped", "doesn't reproduce"),
    (MOVED, GREEN, SIG, False, "skipped", "already fixed"),
    (BUILT, OTHER, SIG, False, "skipped", "sandbox fails differently from Jenkins"),
    (MOVED, OTHER, SIG, False, "skipped", "needs its own triage"),
    (BUILT, INFRA, SIG, False, "error", "couldn't build 162a90a in the sandbox: docker"),
    (BUILT, OTHER, "unknown", True, None, "reproduced"),   # nothing to compare: any failure counts
], ids=["same_head_reproduces", "moved_head_same_error", "same_head_green", "moved_head_green",
        "same_head_other_error", "moved_head_other_error", "infra", "unknown_jenkins_signature"])
def test_judge_reproduction(head, build, jenkins_sig, proceed, status, reason):
    decision = judge_reproduction(built_sha=BUILT, head_sha=head, head_build=build, jenkins_sig=jenkins_sig)
    assert (decision.proceed, decision.status) == (proceed, status)
    assert reason in decision.reason


def test_short_shas_compare_as_the_same_commit():
    decision = judge_reproduction(built_sha=BUILT, head_sha=BUILT[:7], head_build=GREEN, jenkins_sig=SIG)
    assert "doesn't reproduce" in decision.reason


def test_repair_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("REPAIR_ENABLED", "false")
    result = check_repair_eligible(state(), settings=Settings(_env_file=None), find_later_green=never_called)
    assert not result.eligible and "REPAIR_ENABLED=false" in result.reason
