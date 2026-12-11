"""Tests for evals/repair_compare.py: side-by-side report of repair eval result files."""

import json

import pytest

from ci_triage_agent.evals import repair_compare as c
from ci_triage_agent.evals.repair_harness import RepairCaseResult

TEST = "src/test/java/com/acme/FooTest.java"
MAIN = "src/main/java/com/acme/Foo.java"


def run(case_id, attempt=1, *, fixed=True, labels=(), files=(MAIN,), recall=1.0, attempts=1, cost=0.01,
        tokens=5000, summary="fixed it", kind="repair", **extra):
    return {"case_id": case_id, "kind": kind, "attempt": attempt, "status": "fixed" if fixed else "not_fixed",
            "attempts_used": attempts, "tokens": tokens, "cost_usd": cost, "seconds": 20.0,
            "labels": list(labels), "files_changed": list(files), "expected_files": [MAIN],
            "summary": summary, "fixed": fixed, "file_recall": recall if fixed else None, **extra}


def write(tmp_path, name, model, runs, gate=None):
    path = tmp_path / name
    path.write_text(json.dumps({"timestamp": name[:-5], "model": model, "runs": runs,
                                "gate": gate if gate is not None else [{"ok": True}, {"ok": True}]}))
    return path


@pytest.fixture
def files(tmp_path):
    gpt = write(tmp_path, "gpt.json", "openai:gpt-6.2-sol", [
        run("build_16"), run("build_16", 2),
        run("build_19", labels=["culprit-code-removed"], recall=0.0, files=[MAIN], cost=0.02,
            summary="Removed the unused | field"),
        run("build_19", kind="already_fixed", fixed=None, skip_ok=True),
    ])
    gemini = write(tmp_path, "gemini.json", "google_genai:gemini-3.5-flash-lite", [
        run("build_16", cost=0.002), run("build_16", 2, fixed=False, attempts=3, cost=0.004),
        run("build_30", attempts=2, cost=0.008),
        run("build_30", kind="already_fixed", fixed=None, skip_ok=False),
    ], gate=[{"ok": True}, {"ok": False}])
    return gpt, gemini


def test_clean_means_fixed_without_label_and_on_the_real_fix_files():
    assert RepairCaseResult(case_id="a", kind="repair", fixed=True, file_recall=1.0).clean is True
    assert RepairCaseResult(case_id="a", kind="repair", fixed=True, file_recall=1.0, labels=["x"]).clean is False
    assert RepairCaseResult(case_id="a", kind="repair", fixed=True, file_recall=0.0).clean is False   # other file
    assert RepairCaseResult(case_id="a", kind="repair", fixed=False).clean is False
    assert RepairCaseResult(case_id="a", kind="already_fixed").clean is None


def test_metrics_split_clean_and_labelled_fixes(files):
    m = c.metrics(c.load_run(files[0]))
    assert m["Fixed (green build, test counts kept)"] == "3/3"
    assert m["... fixed cleanly (no label, touched the real fix's files)"] == "2/3"
    assert m["... fixed with a reviewer label"] == "1"
    assert m["**Cost per fixed case**, USD"] == "**0.0133**"            # 0.04 for 3 fixes
    assert m["Already-fixed heads skipped"] == "1/1" and m["Gate (repair offered exactly when it should be)"] == "2/2"


def test_failed_runs_count_against_the_fixes(files):
    m = c.metrics(c.load_run(files[1]))
    assert m["Fixed (green build, test counts kept)"] == "2/3"
    assert m["**Cost per fixed case**, USD"] == "**0.0070**"            # 0.014 paid for 2 fixes
    assert m["Mean attempts when fixed"] == "1.50" and m["Already-fixed heads skipped"] == "0/1"


def test_report_has_one_column_per_file_in_order(files):
    text = c.render([c.load_run(f) for f in files])
    assert "| Metric | 1. `openai:gpt-6.2-sol` | 2. `google_genai:gemini-3.5-flash-lite` |" in text
    assert "| Fixed (green build, test counts kept) | 3/3 | 2/3 |" in text


def test_labelled_fixes_are_listed_with_a_safe_summary(files):
    text = c.render([c.load_run(f) for f in files])
    assert "| 1 | build_19 | 1 | culprit-code-removed | Foo.java | Removed the unused \\| field |" in text


def test_per_case_line_shows_gaps_as_a_dash(files):
    text = c.render([c.load_run(f) for f in files])
    assert "| build_16 | 2/2 · attempts 1, 1 · 0.0100 USD | 1/2 · attempts 1, 3 · 0.0030 USD |" in text
    assert "| build_30 | — | 1/1 · attempts 2 · 0.0080 USD |" in text


def test_older_and_newer_files_load(tmp_path):
    path = write(tmp_path, "old.json", "m", [{"case_id": "build_16", "kind": "repair", "fixed": True,
                                             "file_recall": 1.0, "a_future_field": 1}])
    loaded = c.load_run(path)
    assert loaded.repairs[0].cost_usd == 0.0 and loaded.repairs[0].clean


def test_cli_prints_and_saves(files, tmp_path, capsys):
    out = tmp_path / "cmp" / "compare.md"
    assert c.main([str(files[0]), str(files[1]), "--out", str(out)]) == 0
    assert "# Repair eval comparison" in capsys.readouterr().out
    assert out.read_text().startswith("# Repair eval comparison")


def test_cli_missing_file_is_a_clear_error(tmp_path, capsys):
    assert c.main([str(tmp_path / "nope.json")]) == 1
    assert "Not found" in capsys.readouterr().err
