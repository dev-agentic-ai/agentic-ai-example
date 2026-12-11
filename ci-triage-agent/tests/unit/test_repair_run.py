"""Tests for evals/repair_run.py: oracle inputs from the real cases, and the CLI with fakes."""

import json
from pathlib import Path

import pytest

from ci_triage_agent.evals import repair_run
from ci_triage_agent.evals.schema import load_case
from ci_triage_agent.repair.graph import RepairRun
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts, Violation

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"


@pytest.mark.parametrize("case_id, category, signature", [
    ("build_16", "code_bug", "compile:StudentControllerTest.java:cannot find symbol"),
    ("build_17", "test_failure", "tests:StudentControllerTest#getById"),
    ("build_18", "dependency", "dependency:org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99"),
    ("build_19", "config", "tests:StudentAppApplicationTests#contextLoads"),
])
def test_oracle_inputs_from_real_cases(case_id, category, signature):
    case = load_case(CASES_DIR / case_id)
    inputs = repair_run.oracle_inputs(case)
    assert inputs["repo_name"] == "dev-agentic-ai/student-app"
    assert inputs["commit_sha"] == case.meta["built_sha"]
    assert inputs["culprit"]["sha"].startswith(case.expected.culprit_sha) and len(inputs["culprit"]["sha"]) == 40
    assert inputs["category"] == inputs["analysis"]["category"] == category
    assert inputs["jenkins_signature"] == signature
    assert any(k in inputs["analysis"]["key_error_line"] for k in case.expected.key_error_contains)


@pytest.mark.parametrize("case_id", ["build_16", "build_17", "build_18", "build_19"])
def test_oracle_inputs_do_not_leak_the_fix(case_id):
    case = load_case(CASES_DIR / case_id)
    text = json.dumps(repair_run.oracle_inputs(case))
    assert case.expected.fix_sha not in text
    assert case.expected.notes not in text
    # A fix file may appear only where the build log itself names it (e.g. a compile error's path).
    assert all(f in case.log for f in case.expected.fix_files if f in text)


def test_abstain_cases_are_refused():
    with pytest.raises(ValueError, match="no culprit to repair"):
        repair_run.oracle_inputs(load_case(CASES_DIR / "build_21"))


RESULT = RepairResult(
    status="fixed", reason="verified in the sandbox on attempt 2: 4 tests ran", diff="--- a/X\n+++ b/X\n+y\n",
    files_changed=["X"], baseline=BuildResult(passed=False, exit_code=1, error_signature="tests:A#b"),
    final_build=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4)),
    attempts=[Attempt(number=1, summary="skip it", violations=[Violation(rule="test_disabled", detail="x")]),
              Attempt(number=2, summary="revert", build=BuildResult(passed=True, exit_code=0))],
    tokens=12_345, seconds=42.0, violations_attempted=1)


def test_summary_tells_the_story():
    text = repair_run.summarize(RESULT)
    assert "Status:   fixed" in text and "tokens 12,345" in text and "guardrail rejections 1" in text
    assert "  1. skip it -> rejected: test_disabled" in text and "  2. revert -> passed" in text
    assert text.endswith("+y\n")


class FakeSandbox:
    def __init__(self, settings=None):
        self.cleaned = []

    def cleanup(self, workdir):
        self.cleaned.append(workdir)


@pytest.fixture
def cli(monkeypatch, tmp_path):
    sandboxes = []

    def make_sandbox(settings=None):
        sandboxes.append(FakeSandbox())
        return sandboxes[-1]

    calls = {}

    def fake_run(deps, inputs, metadata=None):
        calls.update(inputs=inputs, metadata=metadata)
        return calls["return"]

    # main() calls load_dotenv, which would copy a developer's real .env into os.environ for every later test.
    monkeypatch.setattr(repair_run, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr("ci_triage_agent.repair.sandbox.DockerSandbox", make_sandbox)
    monkeypatch.setattr("ci_triage_agent.repair.models.repair_llm", lambda: object())
    monkeypatch.setattr("ci_triage_agent.repair.graph.run_repair", fake_run)
    return {"calls": calls, "sandboxes": sandboxes, "out": tmp_path / "results"}


def test_cli_runs_one_case_writes_a_report_and_cleans_up(cli, capsys):
    cli["calls"]["return"] = RepairRun(RESULT, workdir="/tmp/sandbox-1")
    code = repair_run.main(["--case", "build_17", "--cases", str(CASES_DIR), "--out", str(cli["out"])])
    assert code == 0
    assert cli["calls"]["metadata"] == {"case": "build_17", "mode": "oracle"}
    report = json.loads(next(cli["out"].glob("repair_build_17_*.json")).read_text())
    assert report["result"]["status"] == "fixed" and report["mode"] == "oracle"
    assert cli["sandboxes"][0].cleaned == ["/tmp/sandbox-1"]
    assert "Status:   fixed" in capsys.readouterr().out


def test_cli_keep_leaves_the_sandbox_and_failure_exits_1(cli, capsys):
    cli["calls"]["return"] = RepairRun(RESULT, workdir="/tmp/sandbox-2")
    assert repair_run.main(["--case", "build_17", "--cases", str(CASES_DIR), "--out", str(cli["out"]), "--keep"]) == 0
    assert cli["sandboxes"][0].cleaned == [] and "Sandbox kept: /tmp/sandbox-2" in capsys.readouterr().out
    cli["calls"]["return"] = RepairRun(RepairResult(status="not_fixed", reason="no luck"))
    assert repair_run.main(["--case", "build_17", "--cases", str(CASES_DIR), "--out", str(cli["out"])]) == 1
