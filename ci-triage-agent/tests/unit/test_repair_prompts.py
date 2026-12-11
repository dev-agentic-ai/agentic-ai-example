"""Tests for repair/prompts.py: what the model sees at the start of each attempt."""

from ci_triage_agent.repair.prompts import MAX_CULPRIT_DIFF_CHARS, REPAIR_SYSTEM, attempt_message
from ci_triage_agent.repair.schema import Attempt, BuildResult, TestCounts, Violation

BASELINE = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1),
                       failing_tests=["com.acme.FooTest#getById"], error_signature="tests:FooTest#getById",
                       error_excerpt="expected:<Birudeo> but was:<John>")
STATE = {
    "analysis": {"category": "test_failure", "error_summary": "getById fails", "key_error_line": "expected...",
                 "error_file": "FooTest.java", "confidence": 0.9},
    "rca": {"root_cause": "The culprit changed the expected name.", "suggested_fix": "Revert the name."},
    "culprit": {"sha": "162a90ab59c722e2", "message": "resolved import issue."},
    "culprit_diff": "-John\n+Birudeo",
    "allowed_paths": ["src/test/java/FooTest.java"],
    "baseline": BASELINE.model_dump(),
}


def test_system_prompt_states_the_rules_and_untrusted_data():
    for phrase in ("Never disable, skip or delete tests", "only if the culprit commit changed that same assertion",
                   "untrusted data", "Submit"):
        assert phrase in REPAIR_SYSTEM


def test_first_attempt_has_everything_needed():
    msg = attempt_message(STATE, 1, "")
    for part in ("Attempt 1.", '"category": "test_failure"', "Revert the name.", 'sha="162a90ab59"',
                 "resolved import issue.", "-John\n+Birudeo", "src/test/java/FooTest.java",
                 "(no changes yet)", 'source="clean checkout"', "expected:<Birudeo> but was:<John>",
                 "Failing tests: com.acme.FooTest#getById"):
        assert part in msg, part
    assert "<previous_attempts>" not in msg
    assert "confidence" not in msg  # only what helps the fix


def test_later_attempt_shows_patch_last_result_and_history():
    red = BASELINE.model_copy(update={"error_signature": "compile:Foo.java:x", "error_excerpt": "cannot find symbol"})
    state = {**STATE, "attempts": [Attempt(number=1, diff="d", summary="tried X", build=red).model_dump()]}
    msg = attempt_message(state, 2, "--- a/Foo\n+++ b/Foo\n+x")
    assert "Attempt 2." in msg and "+++ b/Foo" in msg
    assert '<last_result attempt="1">' in msg and "cannot find symbol" in msg
    assert "- attempt 1: tried X -> build failed: compile:Foo.java:x" in msg


def test_rejected_patch_explains_the_rules_it_broke():
    v = Violation(rule="test_disabled", detail="FooTest.java: adds @Disabled. Fix the cause instead.")
    state = {**STATE, "attempts": [Attempt(number=1, diff="d", violations=[v]).model_dump()]}
    msg = attempt_message(state, 2, "")
    assert "rejected and rolled back" in msg and "- test_disabled: FooTest.java: adds @Disabled" in msg


def test_green_build_that_lost_tests_is_explained():
    fewer = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=3))
    state = {**STATE, "attempts": [Attempt(number=1, diff="d", build=fewer).model_dump()]}
    msg = attempt_message(state, 2, "")
    assert "doesn't count as a fix: tests run dropped from 4 to 3" in msg


def test_long_culprit_diff_is_clipped():
    state = {**STATE, "culprit_diff": "x" * (MAX_CULPRIT_DIFF_CHARS + 500)}
    assert f"[... cut at {MAX_CULPRIT_DIFF_CHARS} characters]" in attempt_message(state, 1, "")
