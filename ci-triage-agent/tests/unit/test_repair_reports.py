"""Tests for repair/reports.py: surefire XML, console fallback, error signatures."""

from pathlib import Path

import pytest

from ci_triage_agent.repair.reports import (
    error_excerpt,
    error_signature,
    failing_tests_from_console,
    parse_surefire,
)

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"


def log(case_id: str) -> str:
    return (CASES_DIR / case_id / "build.log").read_text(encoding="utf-8")


def write_report(folder: Path, name: str, body: str) -> None:
    (folder / f"TEST-{name}.xml").write_text(body, encoding="utf-8")


# ---------- surefire XML ----------

def test_parse_surefire_sums_suites_and_lists_failures(tmp_path):
    write_report(tmp_path, "a", """<testsuite tests="2" failures="1" errors="0" skipped="0">
      <testcase classname="com.acme.ControllerTest" name="getById"><failure message="x"/></testcase>
      <testcase classname="com.acme.ControllerTest" name="list"/></testsuite>""")
    write_report(tmp_path, "b", """<testsuite tests="2" failures="0" errors="1" skipped="1">
      <testcase classname="com.acme.AppTests" name="contextLoads"><error type="IllegalState"/></testcase>
      <testcase classname="com.acme.AppTests" name="later"><skipped/></testcase></testsuite>""")
    counts, failing = parse_surefire(tmp_path)
    assert (counts.run, counts.failures, counts.errors, counts.skipped) == (4, 1, 1, 1)
    assert failing == ["com.acme.ControllerTest#getById", "com.acme.AppTests#contextLoads"]


def test_flaky_test_that_passed_on_rerun_is_not_failing(tmp_path):
    write_report(tmp_path, "f", """<testsuite tests="1" failures="0" errors="0" skipped="0">
      <testcase classname="com.acme.AppTests" name="shouldReturnExpectedResponse">
        <flakyFailure message="expected SUCCESS"/></testcase></testsuite>""")
    counts, failing = parse_surefire(tmp_path)
    assert counts.run == 1 and counts.failed == 0 and failing == []


def test_unreadable_report_is_skipped(tmp_path):
    write_report(tmp_path, "bad", "<testsuite tests='1'")
    write_report(tmp_path, "ok", '<testsuite tests="3" failures="0" errors="0" skipped="0"/>')
    counts, _ = parse_surefire(tmp_path)
    assert counts.run == 3


def test_no_reports_means_zero_counts(tmp_path):
    counts, failing = parse_surefire(tmp_path)
    assert counts.run == 0 and failing == []


# ---------- signatures on the real Jenkins logs ----------

@pytest.mark.parametrize("case_id, expected", [
    ("build_16", "compile:StudentControllerTest.java:cannot find symbol"),
    ("build_17", "tests:StudentControllerTest#getById"),
    ("build_18", "dependency:org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99"),
    ("build_19", "tests:StudentAppApplicationTests#contextLoads"),
])
def test_signature_of_real_failures(case_id, expected):
    output = log(case_id)
    assert error_signature(output, failing_tests_from_console(output)) == expected


def test_signature_ignores_line_numbers_and_paths():
    a = "[ERROR] /work/src/main/java/com/acme/Foo.java:[10,5] cannot find symbol"
    b = "[ERROR] /var/jenkins_home/workspace/job/src/main/java/com/acme/Foo.java:[99,1] cannot find symbol"
    assert error_signature(a, []) == error_signature(b, []) == "compile:Foo.java:cannot find symbol"


def test_signature_matches_xml_and_console_names():
    assert error_signature("", ["com.acme.FooTest#bar"]) == error_signature("", ["FooTest#bar"])


def test_signature_falls_back_to_failed_goal_then_unknown():
    out = "[ERROR] Failed to execute goal org.apache.maven.plugins:maven-checkstyle-plugin:3.6.0:check (x)"
    assert error_signature(out, []) == "goal:maven-checkstyle-plugin:check"
    assert error_signature("something odd", []) == "unknown"


# ---------- excerpt for the LLM ----------

def test_excerpt_keeps_the_root_cause_of_a_context_failure():
    text = error_excerpt(log("build_19"))
    assert "Could not resolve placeholder 'test-key'" in text
    assert len(text) <= 4100


def test_excerpt_of_compile_error_names_the_missing_symbol_with_relative_paths():
    text = error_excerpt(log("build_16"))
    assert "method jsonPath(java.lang.String)" in text
    assert "src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java:[40,28]" in text
    assert "/var/jenkins_home" not in text


def test_excerpt_drops_maven_boilerplate_and_duplicates():
    text = error_excerpt(log("build_17"))
    assert "Re-run Maven" not in text and "[Help 1]" not in text
    assert 'expected:<Birudeo> but was:<John>' in text
    assert len(text.splitlines()) == len(set(text.splitlines()))


def test_excerpt_is_capped():
    output = "\n".join(f"[ERROR] problem number {i}" for i in range(500))
    assert len(error_excerpt(output).splitlines()) == 40


def test_excerpt_strips_any_ci_workspace_but_keeps_repo_folders_named_workspace():
    output = ("[ERROR] /home/jenkins/agent/workspace/my-job/src/main/java/A.java:[3,9] cannot find symbol\n"
              "[ERROR] src/main/java/workspace/tools/B.java:[1,1] cannot find symbol\n")
    text = error_excerpt(output)
    assert "[ERROR] src/main/java/A.java:[3,9]" in text
    assert "src/main/java/workspace/tools/B.java" in text


# ---------- a missing artifact has the same signature in every Maven wording ----------

FIRST_FAILURE = """[ERROR] Failed to execute goal on project student-app: Could not resolve dependencies for project com.saatvik:student-app:jar:0.0.1-SNAPSHOT
[ERROR] dependency: org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 (compile)
[ERROR] \tCould not find artifact org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 in central (https://repo.maven.apache.org/maven2)"""

# Real output of the second sandbox run of build_18: Maven read its cached failure.
CACHED_FAILURE = """[ERROR] Failed to execute goal on project student-app: Could not resolve dependencies for project com.saatvik:student-app:jar:0.0.1-SNAPSHOT
[ERROR] dependency: org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 (compile)
[ERROR] \torg.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 was not found in https://repo.maven.apache.org/maven2 during a previous attempt. This failure was cached in the local repository and resolution is not reattempted until the update interval of central has elapsed or updates are forced"""

OLDER_CACHED = """[ERROR] Failed to execute goal on project student-app: Could not resolve dependencies for project com.saatvik:student-app:jar:0.0.1-SNAPSHOT: Failure to find org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 in https://repo.maven.apache.org/maven2 was cached in the local repository"""

FOLLOWING = """[ERROR] Failed to execute goal on project student-app: Could not resolve dependencies for project com.saatvik:student-app:jar:0.0.1-SNAPSHOT: The following artifacts could not be resolved: org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 (absent)"""


@pytest.mark.parametrize("output", [FIRST_FAILURE, CACHED_FAILURE, OLDER_CACHED, FOLLOWING],
                         ids=["first_failure", "cached_failure", "older_cached", "following_artifacts"])
def test_missing_artifact_signature_is_the_same_in_every_wording(output):
    assert error_signature(output, []) == \
        "dependency:org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99"


def test_unresolvable_project_without_artifact_falls_back_to_the_project():
    out = "[ERROR] Failed to execute goal on project app: Could not resolve dependencies for project com.acme:app:jar:1.0"
    assert error_signature(out, []) == "dependency:com.acme:app:jar:1.0"


def test_console_summary_with_helper_frames():
    """Build #47: the failure was inside a helper the test calls (":43->names:38"), so the
    Jenkins signature fell back to "goal:..." and didn't match the sandbox's test list."""
    log = """[ERROR] Errors:
[ERROR]   StudentServiceImplTest.firstPageIsPageZero:43->names:38 » IllegalArgument -2
[ERROR]   StudentServiceImplTest.secondPageHasTheRest:48->names:38 » IllegalArgument -1
[ERROR]   FooTest.bar:12->Helper.check:7->Helper.deep:3 » NullPointer
[INFO]
[ERROR] Tests run: 6, Failures: 0, Errors: 3, Skipped: 0
[ERROR] Failed to execute goal org.apache.maven.plugins:maven-surefire-plugin:3.5.6:test (default-test)"""
    tests = failing_tests_from_console(log)
    assert tests == ["StudentServiceImplTest#firstPageIsPageZero", "StudentServiceImplTest#secondPageHasTheRest",
                     "FooTest#bar"]
    assert error_signature(log, tests) == ("tests:FooTest#bar,StudentServiceImplTest#firstPageIsPageZero,"
                                           "StudentServiceImplTest#secondPageHasTheRest")
