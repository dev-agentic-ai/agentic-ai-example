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
