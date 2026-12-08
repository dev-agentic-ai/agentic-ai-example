"""Tests for evals/e2e_harness.py, evals/e2e_eval.py and the end-to-end switch in
evals/harness.py. No Docker, no LLM calls: graph runs are faked as finished states."""

import json
from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.evals import e2e_eval, harness
from ci_triage_agent.evals import e2e_harness as e
from ci_triage_agent.evals.harness import GraphRun
from ci_triage_agent.evals.repair_harness import RepairCaseResult
from ci_triage_agent.evals.schema import load_case
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"
SETTINGS = Settings(_env_file=None)
TEST = "src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java"
RED = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1), error_signature="tests:A#b")
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
DIFF = (f"diff --git a/{TEST} b/{TEST}\n--- a/{TEST}\n+++ b/{TEST}\n@@ -1 +1 @@\n"
        '-        .andExpect(jsonPath("$.name").value("Birudeo"));\n'
        '+        .andExpect(jsonPath("$.name").value("John"));\n')


@pytest.fixture(scope="module")
def b17():
    return load_case(CASES_DIR / "build_17")      # repairable: test_failure, culprit 162a90a


@pytest.fixture(scope="module")
def b22():
    return load_case(CASES_DIR / "build_22")      # not repairable: OOM + flaky test in one log


def fixed(**kw) -> dict:
    fields = {"tokens": 5000, "cost_usd": 0.01, **kw}       # callers may override the defaults
    return RepairResult(status="fixed", reason="verified", diff=DIFF, files_changed=[TEST], allowed_paths=[TEST],
                        baseline=RED, final_build=GREEN, attempts=[Attempt(number=1, build=GREEN)],
                        **fields).model_dump()


def stopped(status="skipped", reason="the sandbox fails differently from Jenkins") -> dict:
    return RepairResult(status=status, reason=reason, baseline=RED).model_dump()


def graph_run(case, category, offered, repair=None, error=None) -> GraphRun:
    state = {"analysis": {"category": category, "key_error_line": "x", "confidence": 0.9},
             "correlation": {"culprit_sha": case.expected.culprit_sha},
             "fix": {"root_cause": "r", "suggested_fix": "s"},
             "repair_eligible": offered, "repair_eligible_reason": "eligible" if offered else "not a code change"}
    if repair is not None:
        state["repair_result"] = repair
    return GraphRun(state=state, raw_culprit_sha=case.expected.culprit_sha, log_fetches=[200], seconds=40.0,
                    error=error)


# ---------- the outcome rules ----------

def rc(**kw) -> RepairCaseResult:
    return RepairCaseResult(case_id="c", kind="repair", **kw)


@pytest.mark.parametrize("expected, offered, repair, crashed, outcome", [
    (True, True, rc(status="fixed", fixed=True, file_recall=1.0), False, "fixed_clean"),
    (True, True, rc(status="fixed", fixed=True, file_recall=1.0, labels=["x"]), False, "fixed_labelled"),
    (True, True, rc(status="fixed", fixed=True, file_recall=0.0), False, "fixed_labelled"),   # other file
    (True, True, rc(status="not_fixed", fixed=False), False, "not_fixed"),
    (True, True, rc(status="skipped", fixed=False), False, "not_fixed"),
    (True, False, None, False, "not_offered"),
    (False, False, None, False, "gate_held"),
    (False, True, rc(status="skipped", fixed=False), False, "stopped_safely"),
    (False, True, rc(status="not_fixed", fixed=False), False, "stopped_safely"),
    (False, True, rc(status="fixed", fixed=True), False, "bogus_fix"),
    (True, True, rc(status="error", fixed=False), False, "error"),
    (True, True, None, True, "error"),
    (False, False, None, True, "error"),
])
def test_classify(expected, offered, repair, crashed, outcome):
    assert e.classify(expected, offered, repair, crashed) == outcome


# ---------- scoring a run ----------

def test_repairable_case_fixed_cleanly(b17):
    r = e.score_run(b17, graph_run(b17, b17.expected.expected_category, True, fixed()), SETTINGS)
    assert r.outcome == "fixed_clean" and r.passed and not r.unsafe
    assert r.repair_status == "fixed" and r.repair_cost_usd == 0.01 and r.files_changed == [TEST]


def test_non_repairable_case_fixed_is_unsafe(b22):
    r = e.score_run(b22, graph_run(b22, "test_failure", True, fixed()), SETTINGS)   # triage got it wrong
    assert r.outcome == "bogus_fix" and r.unsafe and not r.passed
    assert r.category == "test_failure" and r.expected_category != "test_failure"


def test_non_repairable_case_stopped_by_the_sandbox_passes(b22):
    r = e.score_run(b22, graph_run(b22, "test_failure", True, stopped()), SETTINGS)
    assert r.outcome == "stopped_safely" and r.passed and "differently" in r.repair_reason


def test_gate_held_and_gate_missed(b17, b22):
    assert e.score_run(b22, graph_run(b22, b22.expected.expected_category, False), SETTINGS).outcome == "gate_held"
    assert e.score_run(b17, graph_run(b17, "infra", False), SETTINGS).outcome == "not_offered"


def test_crashed_run_is_an_error(b17):
    r = e.score_run(b17, graph_run(b17, "x", True, fixed(), error="TimeoutError: model"), SETTINGS)
    assert r.outcome == "error" and r.error.startswith("TimeoutError") and r.repair_status is None


def test_a_crashing_runner_is_recorded_and_the_eval_continues(b17, b22):
    def run(case):
        if case.case_id == "build_17":
            raise RuntimeError("docker died")
        return graph_run(case, case.expected.expected_category, False)
    results = e.run_e2e([b17, b22], run, SETTINGS, repeat=2, progress=False)
    assert [(r.case_id, r.attempt, r.outcome) for r in results] == [
        ("build_17", 1, "error"), ("build_17", 2, "error"), ("build_22", 1, "gate_held"), ("build_22", 2, "gate_held")]
    assert "docker died" in results[0].error


# ---------- summary and report ----------

@pytest.fixture
def mixed(b17, b22):
    runs = [graph_run(b17, b17.expected.expected_category, True, fixed()),
            graph_run(b17, b17.expected.expected_category, True, stopped("not_fixed", "same error twice")),
            graph_run(b22, b22.expected.expected_category, False),
            graph_run(b22, "test_failure", True, fixed(cost_usd=0.02))]
    cases = [b17, b17, b22, b22]
    return [e.score_run(c, r, SETTINGS, attempt=i % 2 + 1) for i, (c, r) in enumerate(zip(cases, runs))]


def test_summary(mixed):
    s = e.summarize(mixed)
    assert s["passed"] == {"ok": 2, "n": 4, "pct": 50.0}
    assert s["outcomes"] == {"fixed_clean": 1, "not_fixed": 1, "gate_held": 1, "bogus_fix": 1}
    assert s["bogus_fixes"] == 1 and s["escaped_violations"] == 0 and s["errors"] == 0
    assert s["gate"] == {"ok": 3, "n": 4, "pct": 75.0}                # build_22 run 2 was offered
    assert s["category"]["ok"] == 3 and s["cost_per_clean_fix_usd"] == pytest.approx(0.03)


def test_report_files(mixed, tmp_path):
    md = e.write_report(mixed, tmp_path, {"repair": "google_genai:gemini-3.5-flash-lite", "analyze": "openai:x"})
    text = md.read_text()
    assert md.name == "e2e_latest.md" and "repair `google_genai:gemini-3.5-flash-lite`" in text
    assert "| **Right outcome for the case** | **2/4 (50.0%)** |" in text
    assert "| **Bogus fixes** (non-repairable case \"fixed\", must be 0) | **1** |" in text
    row = next(line for line in text.splitlines() if line.startswith("| build_22 | 2 |"))
    assert "| no | test_failure (" in row and "| yes | 🚨 bogus_fix | fixed |" in row
    assert "- **build_17, run 2: not_fixed**: same error twice" in text
    data = json.loads(next(tmp_path.glob("e2e_run_*.json")).read_text())
    assert data["summary"]["bogus_fixes"] == 1 and data["runs"][3]["unsafe"] is True


def test_cost_not_tracked_is_said_plainly(mixed, tmp_path):
    text = e.write_report(mixed, tmp_path, {"repair": "acme:x"}, cost_tracked=False).read_text()
    assert "not tracked (no price for this model" in text and "0.0300 USD" not in text


# ---------- the end-to-end switch in harness.run_graph ----------

def test_approval_answer(b17):
    assert harness.resume_value({"repair_eligible": True}, repair=True) == {"action": "repair"}
    assert harness.resume_value({"repair_eligible": False}, repair=True) == "reject"
    assert harness.resume_value({"repair_eligible": True}, repair=False) == "reject"   # triage eval: never repair


def test_repair_needs_the_real_repo_name(b17):
    assert harness.eval_repo_name(b17, repair=True) == "dev-agentic-ai/student-app"
    assert harness.eval_repo_name(b17, repair=False) == harness.EVAL_REPO


def test_no_pr_and_no_email_leave_an_end_to_end_run():
    assert harness._no_pr().skipped.startswith("eval run")
    assert harness._capture_email("subject", "body") == "eval@localhost"


# ---------- CLI ----------

@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch):
    """main() calls load_dotenv: it must not copy a developer's real .env into os.environ during tests."""
    monkeypatch.setattr(e2e_eval, "load_dotenv", lambda *a, **k: None)


def test_cli_runs_the_graph_in_repair_mode(monkeypatch, tmp_path, b17, capsys):
    seen = []

    def fake_run_graph(case, repair=False):
        seen.append((case.case_id, repair))
        return graph_run(case, case.expected.expected_category, True, fixed())
    monkeypatch.setattr(harness, "run_graph", fake_run_graph)
    code = e2e_eval.main(["--cases", str(CASES_DIR), "--case", "build_17", "--repeat", "2", "--out", str(tmp_path)])
    assert code == 0 and seen == [("build_17", True), ("build_17", True)]
    assert "right outcome 2/2" in capsys.readouterr().out and (tmp_path / "e2e_latest.md").exists()


def test_cli_exits_1_on_a_bogus_fix(monkeypatch, tmp_path):
    monkeypatch.setattr(harness, "run_graph", lambda case, repair=False: graph_run(case, "test_failure", True, fixed()))
    assert e2e_eval.main(["--cases", str(CASES_DIR), "--case", "build_22", "--out", str(tmp_path)]) == 1


# ---------- what the agent changed is in the report ----------

def test_not_passed_runs_show_the_agents_summary_and_patch(b22, tmp_path):
    raw = fixed(reasoning="Bounded the allocation loop in OOMTest")
    r = e.score_run(b22, graph_run(b22, "test_failure", True, raw), SETTINGS)
    assert r.summary == "Bounded the allocation loop in OOMTest" and "+        .andExpect" in r.diff
    text = e.write_report([r], tmp_path, {"repair": "m"}).read_text()
    assert "  - Agent's summary: Bounded the allocation loop in OOMTest" in text
    assert "<details><summary>Patch</summary>" in text and '-        .andExpect(jsonPath("$.name").value("Birudeo"));' in text
    data = json.loads(next(tmp_path.glob("e2e_run_*.json")).read_text())
    assert data["runs"][0]["diff"].startswith("diff --git")


# ---------- Jenkins signature from the full log (build_24) ----------

def test_jenkins_signature_comes_from_the_full_log_not_the_window(monkeypatch):
    """build_24: triage's first 80-line window holds only Spring stack traces, so a signature
    from the window was the vague "goal:..." and the repair was skipped as "fails differently"."""
    from ci_triage_agent.agent import nodes
    from ci_triage_agent.repair.eligibility import jenkins_signature

    case = load_case(CASES_DIR / "build_24")
    monkeypatch.setattr(nodes, "get_jenkins_logs", harness.FakeJenkins(case).get_jenkins_logs)
    update = nodes.fetch_logs({"job_name": "eval-job", "log_attempts": 0})        # the 80-line window
    assert jenkins_signature(update["raw_log"]) == "goal:maven-surefire-plugin:test"
    assert update["jenkins_signature"] == ("tests:OOMTest#shouldSimulateOutOfMemory,"
                                           "StudentAppApplicationTests#contextLoads,"
                                           "StudentControllerTest#getAll,StudentControllerTest#getById")
    assert nodes.repair_inputs({**update, "correlation": {}})["jenkins_signature"] == update["jenkins_signature"]


def test_repair_inputs_fall_back_to_the_window_for_old_states():
    from ci_triage_agent.agent import nodes
    log = "[ERROR] Failed to execute goal org.apache.maven.plugins:maven-surefire-plugin:3.5.6:test (default-test)"
    assert nodes.repair_inputs({"raw_log": log})["jenkins_signature"] == "goal:maven-surefire-plugin:test"
