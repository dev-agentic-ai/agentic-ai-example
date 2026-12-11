"""Tests for repair/policy.py: scope, budget and the single stop decision."""

import json

import pytest
from pydantic import ValidationError

from ci_triage_agent.config import DEFAULT_MODEL_PRICES, Settings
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

def test_prices_follow_the_model():
    assert SETTINGS.repair_price == DEFAULT_MODEL_PRICES["openai:gpt-6.2-sol"]   # the default model is priced
    gemini = Settings(_env_file=None, REPAIR_MODEL="google_genai:gemini-3.5-flash-lite")
    assert gemini.repair_cost_tracked and gemini.repair_price.input_usd_per_mtok == 0.30
    unknown = Settings(_env_file=None, REPAIR_MODEL="acme:new-model")
    assert unknown.repair_price is None and not unknown.repair_cost_tracked


def test_switching_model_switches_the_price():
    """2026-12-08: Gemini runs were priced at GPT's rates, and the cap stopped two cheap runs."""
    usage = {"input_tokens": 23_554, "output_tokens": 619}          # build_43, Gemini run 3
    gpt = Settings(_env_file=None)
    gemini = Settings(_env_file=None, REPAIR_MODEL="google_genai:gemini-3.5-flash-lite")
    assert token_cost(usage, gpt)[1] == pytest.approx(0.0533, abs=1e-4)      # over a 0.05 cap
    assert token_cost(usage, gemini)[1] == pytest.approx(0.0086, abs=1e-4)   # its real cost


def test_env_prices_override_and_extend_the_table(monkeypatch):
    monkeypatch.setenv("REPAIR_MODEL_PRICES", json.dumps({
        "google_genai:gemini-3.5-flash-lite": {"input_usd_per_mtok": 0.25, "output_usd_per_mtok": 2.0},
        "acme:new-model": {"input_usd_per_mtok": 1, "output_usd_per_mtok": 4}}))
    s = Settings(_env_file=None)
    assert s.model_price("google_genai:gemini-3.5-flash-lite").input_usd_per_mtok == 0.25   # overridden
    assert s.model_price("acme:new-model").output_usd_per_mtok == 4                          # added
    assert s.model_price("openai:gpt-6.2-sol") == DEFAULT_MODEL_PRICES["openai:gpt-6.2-sol"]  # untouched


@pytest.mark.parametrize("bad", [
    {"acme:x": {"input": 1, "output": 4}},                                   # wrong field names
    {"acme:x": {"input_usd_per_mtok": 1}},                                   # output price missing
    {"acme:x": {"input_usd_per_mtok": -1, "output_usd_per_mtok": 4}},        # negative
])
def test_a_bad_price_override_fails_at_startup(monkeypatch, bad):
    monkeypatch.setenv("REPAIR_MODEL_PRICES", json.dumps(bad))
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_cost_cap_stops_a_run():
    priced = Settings(_env_file=None, REPAIR_COST_CAP_USD=0.05)             # default model: 2 / 10
    _, usd = token_cost({"input_tokens": 20_000, "output_tokens": 1_000}, priced)   # $0.04 + $0.01
    assert usd == pytest.approx(0.05)
    assert "cost cap" in budget_problem({"started_at": 0.0, "tokens": 21_000, "cost_usd": usd}, priced, now=1.0)


def test_token_cost_with_and_without_a_price():
    usage = {"input_tokens": 2_000, "output_tokens": 500}
    assert token_cost(usage, Settings(_env_file=None, REPAIR_MODEL="acme:new-model")) == (2_500, 0.0)
    assert token_cost(usage, SETTINGS) == (2_500, pytest.approx(0.009))     # 2,000 x 2 + 500 x 10, per million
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
