"""Tests for the eval-case schema, plus a check that every real case is valid."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ci_triage_agent.evals import CaseError, ExpectedResult, load_case

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"

VALID = dict(
    failure_class="compile_error",
    key_error_contains="cannot find symbol",
    culprit_sha="1877329",
    fix_sha="162a90a",
    fix_files=["src/test/java/com/acme/FooTest.java"],
    should_abstain=False,
)


def make(**overrides):
    return ExpectedResult(**{**VALID, **overrides})


# ---------- field and consistency rules ----------

def test_valid_label_loads():
    e = make()
    assert e.expected_category == "code_bug"
    assert e.fix_file_names == {"FooTest.java"}


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError, match="extra"):
        make(culprit="1877329")


def test_unknown_class_is_rejected():
    with pytest.raises(ValidationError):
        make(failure_class="segfault")


def test_sha_read_as_number_is_rejected():
    with pytest.raises(ValidationError, match="quotes"):
        make(culprit_sha=1877329)


def test_bad_sha_format_is_rejected():
    with pytest.raises(ValidationError):
        make(culprit_sha="xyz")


def test_abstain_requires_null_culprit():
    with pytest.raises(ValidationError, match="must be null"):
        make(should_abstain=True)


def test_culprit_required_unless_abstaining():
    with pytest.raises(ValidationError, match="required"):
        make(culprit_sha=None)


def test_fix_sha_needs_fix_files():
    with pytest.raises(ValidationError, match="fix_files"):
        make(fix_files=[])


def test_fix_and_culprit_must_differ():
    with pytest.raises(ValidationError, match="same commit"):
        make(fix_sha="1877329")


def test_infra_case_is_valid():
    e = make(failure_class="network", culprit_sha=None, fix_sha=None, fix_files=[], should_abstain=True)
    assert e.expected_category == "infra"


def test_code_caused_oom_maps_to_code_bug():
    assert make(failure_class="oom").expected_category == "code_bug"


def test_culprit_matches_short_and_full_sha():
    e = make()
    assert e.culprit_matches("1877329")
    assert e.culprit_matches("187732980328170725a1a0d0f77449c437b9830d")
    assert not e.culprit_matches("162a90a")
    assert not e.culprit_matches(None)


# ---------- cross-checks against fixtures ----------

def write_case(tmp_path, expected_yaml, log="x\n[ERROR] cannot find symbol\n", shas=("1877329abc",)):
    d = tmp_path / "case_x"
    d.mkdir()
    (d / "expected.yaml").write_text(expected_yaml)
    (d / "build.log").write_text(log)
    (d / "commits.json").write_text(json.dumps([{"sha": s} for s in shas]))
    return d


GOOD_YAML = """
failure_class: compile_error
key_error_contains: "cannot find symbol"
culprit_sha: "1877329"
fix_sha: "162a90a"
fix_files: [FooTest.java]
should_abstain: false
"""


def test_load_case_ok(tmp_path):
    case = load_case(write_case(tmp_path, GOOD_YAML))
    assert case.case_id == "case_x" and len(case.commits) == 1


def test_key_error_must_appear_in_log(tmp_path):
    with pytest.raises(CaseError, match="not found in build.log"):
        load_case(write_case(tmp_path, GOOD_YAML, log="all good"))


def test_culprit_must_be_in_commit_window(tmp_path):
    with pytest.raises(CaseError, match="not in commits.json"):
        load_case(write_case(tmp_path, GOOD_YAML, shas=("aaaaaaa",)))


def test_missing_file_is_reported(tmp_path):
    d = write_case(tmp_path, GOOD_YAML)
    (d / "commits.json").unlink()
    with pytest.raises(CaseError, match="missing commits.json"):
        load_case(d)


# ---------- the real dataset ----------

REAL_CASES = sorted(p for p in CASES_DIR.iterdir() if p.is_dir()) if CASES_DIR.is_dir() else []


@pytest.mark.skipif(not REAL_CASES, reason="no eval cases frozen yet")
@pytest.mark.parametrize("case_dir", REAL_CASES, ids=lambda p: p.name)
def test_real_case_is_valid(case_dir):
    load_case(case_dir)


# ---------- key_error_contains as a list ----------

def test_key_error_string_becomes_list():
    assert make().key_error_contains == ["cannot find symbol"]


def test_key_error_list_matches_any():
    e = make(key_error_contains=["shouldReturnExpectedResponse", "expected: <SUCCESS> but was: <FAILURE>"])
    assert e.key_error_matches("[ERROR] Tests: expected: <SUCCESS>   but was: <FAILURE>")
    assert e.key_error_matches("StudentAppApplicationTests.SHOULDRETURNEXPECTEDRESPONSE failed")
    assert not e.key_error_matches("BUILD FAILURE")
    assert not e.key_error_matches(None)


def test_key_error_empty_list_is_rejected():
    with pytest.raises(ValidationError):
        make(key_error_contains=[])


def test_key_error_too_short_is_rejected():
    with pytest.raises(ValidationError, match="at least 3"):
        make(key_error_contains=["ok", "cannot find symbol"])


def test_every_key_error_alternative_must_be_in_log(tmp_path):
    yaml_text = GOOD_YAML.replace('key_error_contains: "cannot find symbol"',
                                  'key_error_contains: ["cannot find symbol", "not in this log"]')
    with pytest.raises(CaseError, match="not in this log"):
        load_case(write_case(tmp_path, yaml_text))
