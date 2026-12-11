import pytest

from ci_triage_agent.agent.report import MAX_SUBJECT_CHARS, format_rca_email

SHA = "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0"


def _state(**overrides):
    state = {
        "job_name": "shop-build",
        "build_number": 42,
        "build_status": "FAILURE",
        "build_url": "http://jenkins.test/job/shop-build/42/",
        "analysis": {
            "category": "code_bug",
            "error_summary": "NullPointerException in OrderService",
            "key_error_line": "java.lang.NullPointerException at OrderService.java:42",
            "error_file": "OrderService.java",
            "confidence": 0.9,
        },
        "commits": [
            {"sha": SHA, "message": "Refactor order totals\n\nbody", "author": "Dev One", "files": []}
        ],
        "correlation": {"culprit_sha": SHA, "reasoning": "Touches OrderService.java", "confidence": 0.8},
        "fix": {
            "root_cause": "Null discount not handled",
            "suggested_fix": "Add a null check",
            "patch": None,
            "needs_human_review": False,
        },
    }
    state.update(overrides)
    return state


def test_subject_and_body_contain_key_facts():
    subject, body = format_rca_email(_state())
    assert "shop-build #42" in subject
    assert "code_bug" in subject
    assert SHA[:10] in body
    assert "Dev One" in body
    assert "Refactor order totals" in body
    assert "Add a null check" in body
    assert "PROPOSED PATCH" not in body


def test_no_culprit_is_stated_plainly():
    state = _state(correlation={"culprit_sha": None, "reasoning": "Nothing fits", "confidence": 0.1})
    _, body = format_rca_email(state)
    assert "No commit could be tied to this failure" in body


def test_patch_and_review_note_included_when_present():
    fix = {"root_cause": "x", "suggested_fix": "y", "patch": "--- a\n+++ b", "needs_human_review": True}
    _, body = format_rca_email(_state(fix=fix))
    assert "PROPOSED PATCH" in body
    assert "--- a" in body
    assert "uncertain" in body


def test_subject_is_capped():
    analysis = {**_state()["analysis"], "error_summary": "x" * 500}
    subject, _ = format_rca_email(_state(analysis=analysis))
    assert len(subject) <= MAX_SUBJECT_CHARS


# ---- commit window line ----------------------------------------------------
def test_body_shows_built_commit_window():
    _, body = format_rca_email(_state(commit_sha=SHA, commit_window="built_sha"))
    assert f"up to built commit {SHA[:10]}" in body


@pytest.mark.parametrize("window, reason", [("latest", "Jenkins recorded no commit"),
                                            ("latest_fallback", "not on GitHub")])
def test_body_warns_when_window_is_not_anchored(window, reason):
    _, body = format_rca_email(_state(commit_sha=SHA, commit_window=window))
    assert reason in body and "culprit may be outside this window" in body


def test_body_has_no_commit_line_when_unknown():
    _, body = format_rca_email(_state())
    assert "Commits:" not in body


# ---- REPAIR ATTEMPT section (step 9) ---------------------------------------
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts, Violation

DIFF = "--- a/X.java\n+++ b/X.java\n-a\n+b"


def repair(**kw):
    base = dict(status="fixed", reason="verified on attempt 1", diff=DIFF, files_changed=["X.java"],
                baseline=BuildResult(passed=False, exit_code=1),
                final_build=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4)),
                attempts=[Attempt(number=1, summary="fix it")], tokens=6000, seconds=29.6)
    return RepairResult(**{**base, **kw}).model_dump()


def test_no_repair_section_for_email_only_runs():
    _, body = format_rca_email(_state())
    assert "REPAIR ATTEMPT" not in body


def test_fixed_repair_shows_the_verified_patch():
    _, body = format_rca_email(_state(repair_result=repair()))
    assert "REPAIR ATTEMPT\nStatus:    fixed: verified on attempt 1" in body
    assert "Changed:   X.java" in body and "Effort:    1 attempt, 6,000 tokens, 30 s" in body
    assert "Verified patch (not applied anywhere yet" in body and body.rstrip().endswith("+b")


def test_label_and_cost_are_shown_when_present():
    _, body = format_rca_email(_state(repair_result=repair(labels=["test-expectation-changed"], cost_usd=0.04)))
    assert "Labels:    test-expectation-changed (a test's expected value changed" in body and ", $0.04" in body


def test_not_fixed_lists_attempts_and_proposes_nothing():
    attempts = [Attempt(number=1, summary="skip it", violations=[Violation(rule="test_disabled", detail="x")]),
                Attempt(number=2, summary="try", build=BuildResult(passed=False, exit_code=1, error_signature="t:A#b"))]
    _, body = format_rca_email(_state(repair_result=RepairResult(
        status="not_fixed", reason="same error twice", attempts=attempts).model_dump()))
    assert "  1. skip it -> rejected by the guardrails: test_disabled" in body
    assert "  2. try -> build failed: t:A#b" in body and "No patch is proposed." in body
    assert "Verified patch" not in body


@pytest.mark.parametrize("status, reason", [("skipped", "already fixed at abc1234"), ("error", "model call failed")])
def test_skipped_and_error_show_the_reason(status, reason):
    _, body = format_rca_email(_state(repair_result=RepairResult(status=status, reason=reason).model_dump()))
    assert f"Status:    {status}: {reason}" in body and "Attempts:" not in body


def test_long_diff_is_cut():
    _, body = format_rca_email(_state(repair_result=repair(diff="+x\n" * 3000)))
    assert "[... diff cut]" in body


def test_relation_to_the_culprit_is_shown_without_markdown():
    from ci_triage_agent.repair.schema import CulpritRelation
    relation = CulpritRelation(path="src/test/java/FooTest.java", kind="restores", assertion=True, lines=1)
    _, body = format_rca_email(_state(repair_result=repair(culprit_relations=[relation])))
    assert f"Relation:  Restores the assertion in FooTest.java to its value before {SHA[:7]} changed it." in body
