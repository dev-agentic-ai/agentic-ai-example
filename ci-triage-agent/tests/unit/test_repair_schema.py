"""Tests for the Repair Agent's data models and settings (plan step 1)."""

import pytest
from pydantic import ValidationError

from ci_triage_agent.config import Settings
from ci_triage_agent.repair import (
    TOOL_ARG_MODELS,
    Attempt,
    BuildResult,
    EditFile,
    ReadFile,
    RepairResult,
    SearchRepo,
    Submit,
    TestCounts,
    Violation,
)

RED = BuildResult(
    passed=False,
    exit_code=1,
    counts=TestCounts(run=9, failures=1),
    failing_tests=["StudentControllerTest#getById"],
    error_excerpt='JSON path "$.name" expected:<Birudeo> but was:<John>',
)
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=9))
DIFF = "--- a/X.java\n+++ b/X.java\n@@ -1 +1 @@\n-a\n+b\n"


def fixed(**overrides) -> RepairResult:
    base = dict(status="fixed", reason="verified green", diff=DIFF, files_changed=["X.java"],
                baseline=RED, final_build=GREEN)
    return RepairResult(**{**base, **overrides})


# ---------- TestCounts / BuildResult ----------

def test_counts_reject_negative_numbers():
    with pytest.raises(ValidationError):
        TestCounts(run=-1)


def test_counts_failed_adds_failures_and_errors():
    assert TestCounts(run=5, failures=1, errors=2).failed == 3


def test_red_and_green_builds_are_valid():
    assert not RED.passed and GREEN.passed


@pytest.mark.parametrize(
    "bad",
    [
        dict(exit_code=1),
        dict(counts=TestCounts(run=9, failures=1)),
        dict(failing_tests=["A#b"]),
        dict(infra_error=True),
    ],
    ids=["nonzero_exit", "failure_count", "failing_test_listed", "infra_error"],
)
def test_passed_build_must_be_consistent(bad):
    with pytest.raises(ValidationError, match="passed build"):
        BuildResult(**{"passed": True, "exit_code": 0, **bad})


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError, match="extra"):
        BuildResult(passed=False, exit_code=1, stdout="...")


def test_build_round_trips_through_dict():
    """State stores model_dump() dicts; they must validate back unchanged."""
    assert BuildResult.model_validate(RED.model_dump()) == RED


# ---------- Violation / Attempt ----------

def test_violation_rule_must_be_known():
    Violation(rule="test_disabled", detail="adds @Disabled")
    with pytest.raises(ValidationError):
        Violation(rule="made_up_rule", detail="x")


def test_violation_needs_a_reason():
    with pytest.raises(ValidationError):
        Violation(rule="test_disabled", detail="")


def test_attempt_numbers_start_at_one():
    with pytest.raises(ValidationError):
        Attempt(number=0)


def test_rejected_attempt_has_no_build():
    v = Violation(rule="path_not_allowed", detail="Jenkinsfile")
    Attempt(number=1, violations=[v])
    with pytest.raises(ValidationError, match="rolled back"):
        Attempt(number=1, violations=[v], build=RED)


# ---------- RepairResult: "fixed" needs evidence ----------

def test_fixed_with_full_evidence_is_valid():
    assert fixed().status == "fixed"


@pytest.mark.parametrize(
    "overrides, message",
    [
        (dict(diff=""), "non-empty diff"),
        (dict(files_changed=[]), "non-empty diff"),
        (dict(final_build=None), "passed final_build"),
        (dict(final_build=RED), "passed final_build"),
        (dict(baseline=None), "failing baseline"),
        (dict(baseline=GREEN), "failing baseline"),
    ],
    ids=["no_diff", "no_files", "no_final_build", "red_final_build", "no_baseline", "green_baseline"],
)
def test_fixed_without_evidence_is_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        fixed(**overrides)


@pytest.mark.parametrize("status", ["not_fixed", "skipped", "aborted", "error"])
def test_other_statuses_need_only_a_reason(status):
    assert RepairResult(status=status, reason="stopped").diff == ""


def test_status_must_be_known():
    with pytest.raises(ValidationError):
        RepairResult(status="repaired", reason="x")


def test_reason_is_required():
    with pytest.raises(ValidationError):
        RepairResult(status="skipped", reason="")


def test_result_round_trips_with_nested_models():
    attempt = Attempt(number=1, diff=DIFF, summary="revert expected name", build=GREEN)
    result = fixed(attempts=[attempt], labels=["test-expectation-changed"])
    assert RepairResult.model_validate(result.model_dump()) == result


# ---------- tool arguments ----------

def test_edit_must_change_something():
    with pytest.raises(ValidationError, match="change nothing"):
        EditFile(path="A.java", old_text="x", new_text="x")


def test_edit_needs_old_text():
    with pytest.raises(ValidationError):
        EditFile(path="A.java", old_text="", new_text="y")


def test_edit_may_delete_text():
    assert EditFile(path="A.java", old_text="unused();", new_text="").new_text == ""


@pytest.mark.parametrize(
    "model, kwargs",
    [(ReadFile, dict(path="A.java", start_line=0)), (SearchRepo, dict(text="x")), (Submit, dict(summary=""))],
    ids=["read_line_zero", "search_one_char", "empty_summary"],
)
def test_tool_args_are_validated(model, kwargs):
    with pytest.raises(ValidationError):
        model(**kwargs)


def test_tool_schemas_describe_themselves_to_the_llm():
    """bind_tools sends the docstring and field descriptions to the model."""
    names = [m.__name__ for m in TOOL_ARG_MODELS]
    assert names == ["ListFiles", "ReadFile", "SearchRepo", "EditFile", "Submit"]
    for model in TOOL_ARG_MODELS:
        schema = model.model_json_schema()
        assert schema.get("description"), f"{model.__name__} has no docstring"
        for field, spec in schema["properties"].items():
            assert spec.get("description"), f"{model.__name__}.{field} has no description"
            assert spec.get("type") in {"string", "integer"}, f"{model.__name__}.{field} is not flat"


# ---------- settings ----------

def test_repair_settings_defaults():
    s = Settings(_env_file=None)
    assert s.repair_max_attempts == 3
    assert s.repair_min_confidence == 0.7
    assert s.github_pr_token is None
    assert s.repo_mirror_dir.name == ".mirrors"


def test_repair_settings_read_from_env(monkeypatch):
    monkeypatch.setenv("REPAIR_MODEL", "google_genai:some-model")
    monkeypatch.setenv("REPAIR_MAX_ATTEMPTS", "2")
    s = Settings(_env_file=None)
    assert s.repair_model == "google_genai:some-model"
    assert s.repair_max_attempts == 2


@pytest.mark.parametrize("name, value", [("REPAIR_MAX_ATTEMPTS", "0"), ("REPAIR_MAX_ATTEMPTS", "9"),
                                         ("REPAIR_MIN_CONFIDENCE", "1.5"), ("REPAIR_COST_CAP_USD", "0")])
def test_repair_settings_reject_out_of_range(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
