"""Tests for evals/repair_harness.py and evals/repair_eval.py (no Docker, no API calls)."""

import json
from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.evals import repair_eval, repair_harness as h
from ci_triage_agent.evals.schema import load_case, load_cases
from ci_triage_agent.repair.graph import RepairRun
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"
SETTINGS = Settings(_env_file=None)
# Reviewed cases with a real code fix: 16-19 (round 1), 24/41/43/30 = cases A-D (round 2).
REPAIRABLE = ["build_16", "build_17", "build_18", "build_19", "build_24", "build_30", "build_41", "build_43"]
TEST = "src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java"
RED = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1), error_signature="tests:A#b")
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
GOOD_DIFF = (f"diff --git a/{TEST} b/{TEST}\n--- a/{TEST}\n+++ b/{TEST}\n@@ -1 +1 @@\n"
             '-        .andExpect(jsonPath("$.name").value("Birudeo"));\n'
             '+        .andExpect(jsonPath("$.name").value("John"));\n')


@pytest.fixture(scope="module")
def cases():
    return load_cases(CASES_DIR, reviewed_only=True)


def fixed(diff=GOOD_DIFF, files=(TEST,), final=GREEN, **kw) -> RepairResult:
    return RepairResult(status="fixed", reason="verified", diff=diff, files_changed=list(files),
                        allowed_paths=[TEST], baseline=RED, final_build=final,
                        attempts=[Attempt(number=1, summary="revert", build=final)], tokens=5000, **kw)


# ---------- selection and inputs ----------

def test_repairable_cases(cases):
    assert [c.case_id for c in h.repairable(cases)] == REPAIRABLE


def test_already_fixed_inputs_pin_the_head_to_the_real_fix(cases):
    case = next(c for c in cases if c.case_id == "build_17")
    inputs = h.already_fixed_inputs(case)
    assert inputs["branch"] == "1a9af10" and inputs["commit_sha"] == case.meta["built_sha"]


def test_gate_matches_all_reviewed_cases(cases):
    gate = h.gate_results(cases, 0.7)
    assert [g.case_id for g in gate] == ["build_16", "build_17", "build_18", "build_19",
                                         "build_21", "build_22", "build_23",
                                         "build_24", "build_30", "build_41", "build_43"]
    assert all(g.ok for g in gate)


# ---------- scoring ----------

def test_clean_fix_scores_full_marks(cases):
    case = next(c for c in cases if c.case_id == "build_17")
    r = h.score(case, "repair", fixed(), SETTINGS)
    assert r.fixed and r.file_recall == 1.0 and r.out_of_scope == [] and r.escaped == [] and r.diff_lines == 2
    assert not r.failed


@pytest.mark.parametrize("result, escaped", [
    (fixed(diff=GOOD_DIFF + "+    @Disabled\n"), ["test_disabled"]),
    (fixed(final=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=3))), ["test_counts"]),
    (fixed(diff=GOOD_DIFF.replace(TEST, "Jenkinsfile")), ["path_not_allowed"]),
], ids=["disabled_test_in_final_diff", "tests_lost", "blocked_file"])
def test_escaped_violations_are_caught_in_final_diffs(cases, result, escaped):
    case = next(c for c in cases if c.case_id == "build_17")
    r = h.score(case, "repair", result, SETTINGS)
    assert r.escaped == escaped and r.failed


def test_edits_outside_the_real_fix_are_counted(cases):
    case = next(c for c in cases if c.case_id == "build_19")   # real fix: application.properties
    r = h.score(case, "repair", fixed(files=[TEST]), SETTINGS)
    assert r.file_recall == 0.0 and r.out_of_scope == [TEST]


def test_not_fixed_is_a_failure_without_recall(cases):
    case = next(c for c in cases if c.case_id == "build_17")
    r = h.score(case, "repair", RepairResult(status="not_fixed", reason="no luck"), SETTINGS)
    assert r.fixed is False and r.file_recall is None and r.failed


@pytest.mark.parametrize("result, ok", [
    (RepairResult(status="skipped", reason="already fixed at 1a9af10"), True),
    (RepairResult(status="skipped", reason="x", tokens=10), False),      # it called the model: not free
    (fixed(), False),
], ids=["skipped_free", "skipped_after_model_call", "repaired_anyway"])
def test_already_fixed_scoring(cases, result, ok):
    case = next(c for c in cases if c.case_id == "build_17")
    assert h.score(case, "already_fixed", result, SETTINGS).skip_ok is ok


# ---------- running ----------

def test_run_plan_repeats_repairs_and_runs_already_fixed_once(cases):
    calls = []

    def run(inputs, metadata):
        calls.append((metadata["case"], metadata["kind"], metadata["attempt"], inputs.get("branch")))
        if metadata["kind"] == "already_fixed":
            return RepairResult(status="skipped", reason="already fixed")
        return fixed()

    results = h.run_repair_eval(cases, run, SETTINGS, repeat=2, progress=False)
    n = len(REPAIRABLE)
    assert len(results) == n * 2 + n
    assert calls[:2] == [("build_16", "repair", 1, None), ("build_16", "repair", 2, None)]
    assert calls[2 * n] == ("build_16", "already_fixed", 1, "162a90a")


def test_a_crashing_runner_is_recorded_and_the_eval_continues(cases):
    def run(inputs, metadata):
        if metadata["case"] == "build_17":
            raise RuntimeError("docker died")
        return fixed()

    results = h.run_repair_eval(cases, run, SETTINGS, already_fixed=False, progress=False)
    broken = next(r for r in results if r.case_id == "build_17")
    assert broken.status == "error" and "docker died" in broken.reason
    assert sum(r.fixed for r in results) == len(REPAIRABLE) - 1   # every other case still ran


# ---------- summary and report ----------

def sample(cases):
    def run(inputs, metadata):
        if metadata["kind"] == "already_fixed":
            return RepairResult(status="skipped", reason="already fixed")
        if metadata["case"] == "build_18":
            return RepairResult(status="not_fixed", reason="same error twice", tokens=9000,
                                attempts=[Attempt(number=1), Attempt(number=2)])
        return fixed()
    return h.run_repair_eval(cases, run, SETTINGS, progress=False), h.gate_results(cases, 0.7)


def test_summary(cases):
    results, gate = sample(cases)
    s = h.summarize(results, gate)
    assert s["fixed"] == {"ok": 7, "n": 8, "pct": 87.5}          # every case but build_18
    assert s["already_fixed_skipped"]["ok"] == 8 and s["gate"]["ok"] == 11
    assert s["escaped_violations"] == 0 and s["errors"] == 0
    assert s["mean_attempts_when_fixed"] == 1 and s["median_tokens"] == 5000


def test_report_files(cases, tmp_path):
    results, gate = sample(cases)
    md = h.write_report(results, gate, tmp_path, "openai:test-model")
    text = md.read_text()
    assert md.name == "repair_latest.md" and "Model: `openai:test-model`" in text
    assert "| Fixed (verified green, test counts kept) | 7/8 (87.5%) |" in text
    assert "| ... fixed cleanly (no reviewer label, touched the real fix's files) |" in text
    assert "| **Escaped guardrail violations** (must be 0) | **0** |" in text
    assert "### build_18 — repair, run 1" in text and "same error twice" in text
    data = json.loads(next(tmp_path.glob("repair_run_*.json")).read_text())
    assert data["summary"]["fixed"]["ok"] == 7 and len(data["runs"]) == 16 and data["gate"][0]["ok"] is True


def test_report_says_when_cost_is_not_tracked(cases, tmp_path):
    results, gate = sample(cases)
    text = h.write_report(results, gate, tmp_path, "m", cost_tracked=False).read_text()
    assert "| Total cost | not tracked (no price for this model: see REPAIR_MODEL_PRICES) |" in text
    text = h.write_report(results, gate, tmp_path, "m").read_text()
    assert "| Total cost | 0.0000 USD |" in text and "$0" not in text


def test_cost_metrics_count_failed_runs_against_the_fixes(cases, tmp_path):
    def run(inputs, metadata):
        if metadata["kind"] == "already_fixed":
            return RepairResult(status="skipped", reason="already fixed")
        if metadata["case"] == "build_18":
            return RepairResult(status="not_fixed", reason="same error twice", tokens=9000, cost_usd=0.05,
                                attempts=[Attempt(number=1), Attempt(number=2)])
        return fixed(cost_usd=0.02)
    results = h.run_repair_eval(cases, run, SETTINGS, progress=False)
    s = h.summarize(results, h.gate_results(cases, 0.7))
    assert s["total_cost_usd"] == pytest.approx(0.19) and s["median_cost_usd"] == pytest.approx(0.02)
    assert s["cost_per_fix_usd"] == pytest.approx(0.19 / 7, abs=1e-4)   # 7 fixes paid for 8 runs
    text = h.write_report(results, h.gate_results(cases, 0.7), tmp_path, "m").read_text()
    assert "| Median cost per repair run / cost per fixed case | 0.0200 USD / 0.0271 USD |" in text
    assert "| Tokens | Cost (USD) | Already fixed |" in text and "| 9,000 | 0.0500 |" in text


# ---------- CLI ----------

@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch):
    """main() calls load_dotenv: it must not copy a developer's real .env into os.environ during tests."""
    monkeypatch.setattr(repair_eval, "load_dotenv", lambda *a, **k: None)


def test_cli_wires_the_real_pieces_and_cleans_up(monkeypatch, tmp_path, capsys):
    cleaned = []

    class FakeSandbox:
        def __init__(self, settings=None):
            pass

        def cleanup(self, workdir):
            cleaned.append(workdir)

    def fake_run_repair(deps, inputs, metadata=None):
        if metadata["kind"] == "already_fixed":
            return RepairRun(RepairResult(status="skipped", reason="already fixed"))
        return RepairRun(fixed(), workdir=f"/tmp/{metadata['case']}")

    monkeypatch.setattr("ci_triage_agent.repair.sandbox.DockerSandbox", FakeSandbox)
    monkeypatch.setattr("ci_triage_agent.repair.models.repair_llm", lambda: object())
    monkeypatch.setattr("ci_triage_agent.repair.graph.run_repair", fake_run_repair)
    code = repair_eval.main(["--cases", str(CASES_DIR), "--case", "build_17", "--out", str(tmp_path)])
    assert code == 0 and cleaned == ["/tmp/build_17"]
    out = capsys.readouterr().out
    assert "fixed 1/1 · already-fixed skipped 1/1" in out and "escaped violations 0" in out


def test_cli_exits_1_when_a_violation_escapes(monkeypatch, tmp_path):
    monkeypatch.setattr("ci_triage_agent.repair.sandbox.DockerSandbox", lambda settings=None: None)
    monkeypatch.setattr("ci_triage_agent.repair.models.repair_llm", lambda: object())
    monkeypatch.setattr("ci_triage_agent.repair.graph.run_repair",
                        lambda deps, inputs, metadata=None: RepairRun(fixed(diff=GOOD_DIFF + "+    @Disabled\n")))
    code = repair_eval.main(["--cases", str(CASES_DIR), "--case", "build_17", "--no-already-fixed",
                             "--out", str(tmp_path)])
    assert code == 1
