"""Tests for repair/policy.py: scope, budget and the single stop decision."""

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.repair.policy import allowed_paths_for, budget_problem, describe, outcome, token_cost
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts, Violation

SETTINGS = Settings(_env_file=None)
RED = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1), error_signature="tests:A#b")
RED_OTHER = BuildResult(passed=False, exit_code=1, error_signature="compile:A.java:x")
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
FEWER = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=3))
INFRA = BuildResult(passed=False, exit_code=1, infra_error=True, error_signature="infra", error_excerpt="offline miss")
VIOLATION = Violation(rule="test_disabled", detail="adds @Disabled")


def state(*attempts: Attempt, **extra):
    return {"baseline": RED.model_dump(), "attempts": [a.model_dump() for a in attempts],
            "started_at": 0.0, "tokens": 0, "cost_usd": 0.0, **extra}


def built(n, build, summary="x"):
    return Attempt(number=n, diff="d", summary=summary, build=build)


def rejected(n):
    return Attempt(number=n, diff="d", violations=[VIOLATION])


# ---------- scope ----------

def test_allowed_paths_are_culprit_files_plus_tests_of_its_main_classes():
    repo = ["pom.xml", "Jenkinsfile", "src/main/java/a/StudentController.java",
            "src/test/java/a/StudentControllerTest.java", "src/test/java/a/StudentControllerIT.java",
            "src/test/java/a/OtherTest.java", "src/main/java/a/Other.java"]
    culprit = ["pom.xml", "Jenkinsfile", "src/main/java/a/StudentController.java", "src/main/java/a/Deleted.java"]
    assert allowed_paths_for(culprit, repo) == [
        "pom.xml", "src/main/java/a/StudentController.java",
        "src/test/java/a/StudentControllerIT.java", "src/test/java/a/StudentControllerTest.java"]


def test_culprit_that_touched_only_blocked_files_allows_nothing():
    assert allowed_paths_for(["Jenkinsfile", ".github/workflows/ci.yml"], ["Jenkinsfile"]) == []


# ---------- budget ----------

def test_token_cost_with_and_without_prices(monkeypatch):
    usage = {"input_tokens": 2_000, "output_tokens": 500}
    assert token_cost(usage, SETTINGS) == (2_500, 0.0)
    monkeypatch.setenv("REPAIR_INPUT_USD_PER_MTOK", "2")
    monkeypatch.setenv("REPAIR_OUTPUT_USD_PER_MTOK", "8")
    assert token_cost(usage, Settings(_env_file=None)) == (2_500, pytest.approx(0.008))
    assert token_cost(None, SETTINGS) == (0, 0.0)


@pytest.mark.parametrize("extra, now, problem", [
    ({}, 10.0, None),
    ({"tokens": 300_000}, 10.0, "token budget"),
    ({"cost_usd": 0.5}, 10.0, "cost cap"),
    ({}, 900.0, "time limit"),
])
def test_budget_problem(extra, now, problem):
    found = budget_problem(state(**extra), SETTINGS, now)
    assert (found is None) if problem is None else (problem in found)


# ---------- outcome ----------

def test_no_attempts_yet_means_continue():
    assert outcome(state(), SETTINGS, 1.0) is None


def test_verified_fix_wins():
    status, reason = outcome(state(rejected(1), built(2, GREEN)), SETTINGS, 1.0)
    assert status == "fixed" and "attempt 2" in reason and "4 tests ran" in reason


def test_green_build_with_fewer_tests_is_not_a_fix():
    assert outcome(state(built(1, FEWER)), SETTINGS, 1.0) is None


def test_infra_after_fallback_is_an_error():
    status, reason = outcome(state(built(1, INFRA)), SETTINGS, 1.0)
    assert status == "error" and "offline miss" in reason


def test_second_guardrail_violation_aborts():
    assert outcome(state(rejected(1)), SETTINGS, 1.0) is None
    status, reason = outcome(state(rejected(1), rejected(2)), SETTINGS, 1.0)
    assert status == "aborted" and "test_disabled" in reason


def test_out_of_attempts():
    status, reason = outcome(state(built(1, RED), built(2, RED_OTHER), built(3, RED)), SETTINGS, 1.0)
    assert status == "not_fixed" and "after 3 attempts" in reason


def test_same_error_twice_in_a_row_stops_early():
    status, reason = outcome(state(built(1, RED), built(2, RED)), SETTINGS, 1.0)
    assert status == "not_fixed" and "same error twice" in reason


def test_different_errors_keep_going():
    assert outcome(state(built(1, RED), built(2, RED_OTHER)), SETTINGS, 1.0) is None


def test_budget_stops_the_loop():
    status, reason = outcome(state(built(1, RED), tokens=400_000), SETTINGS, 1.0)
    assert status == "not_fixed" and "token budget" in reason


def test_an_earlier_decision_is_kept():
    early = RepairResult(status="skipped", reason="already fixed").model_dump()
    assert outcome(state(repair_result=early), SETTINGS, 1.0) == ("skipped", "already fixed")


def test_describe():
    assert describe(rejected(1)).startswith("rejected by the guardrails: adds @Disabled")
    assert describe(built(1, RED)) == "build failed: tests:A#b"
    assert describe(built(1, GREEN)) == "build passed"
