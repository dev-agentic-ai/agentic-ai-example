"""Unit tests for the eval harness fakes and scoring (no LLM, no LangGraph run)."""

import pytest

from ci_triage_agent.evals.harness import (
    FakeGitHub,
    FakeJenkins,
    score_case,
    summarize,
    unstable_cases,
    write_report,
)
from ci_triage_agent.evals.schema import EvalCase, ExpectedResult

CULPRIT = "1877329" + "a" * 33
OTHER = "162a90a" + "b" * 33


def make_case(**label_overrides):
    labels = dict(
        failure_class="compile_error",
        key_error_contains="cannot find symbol",
        culprit_sha="1877329",
        fix_sha="162a90a",
        fix_files=["src/test/java/com/acme/FooTest.java"],
        should_abstain=False,
    )
    labels.update(label_overrides)
    log = "\n".join(["Downloading from central: x"] + [f"line {i}" for i in range(300)]
                    + ["[ERROR] Foo.java:[40,28] cannot find symbol"])
    commits = [
        {"sha": OTHER, "message": "newer", "author": "a", "date": "",
         "files": [{"filename": "B.java", "status": "modified", "additions": 1, "deletions": 0,
                    "patch": "x" * 5000}]},
        {"sha": CULPRIT, "message": "older", "author": "a", "date": "", "files": []},
    ]
    return EvalCase(case_id="case_x", path=".", expected=ExpectedResult(**labels), log=log,
                    commits=commits, meta={"result": "SUCCESS", "build_url": "http://j/1/"})


def state(category="code_bug", key_line="[ERROR] Foo.java:[40,28] cannot find symbol",
          culprit=CULPRIT, fix_text="Add the missing import in FooTest.java"):
    return {
        "analysis": {"category": category, "key_error_line": key_line, "confidence": 0.9,
                     "error_summary": "", "error_file": "FooTest.java"},
        "correlation": {"culprit_sha": culprit, "reasoning": "r", "confidence": 0.8},
        "fix": {"root_cause": "rc", "suggested_fix": fix_text, "patch": None, "needs_human_review": False},
    }


# ---------- fakes ----------

def test_fake_jenkins_truncates_and_drops_noise_like_the_real_tool():
    jenkins = FakeJenkins(make_case())
    build = jenkins.get_jenkins_logs("job", max_lines=80)
    assert build.log_truncated
    assert "Downloading from" not in build.log
    assert build.log.rstrip().endswith("cannot find symbol")
    assert jenkins.windows == [80]


def test_fake_jenkins_always_reports_failure_so_cases_are_triaged():
    case = make_case()  # meta says SUCCESS
    assert FakeJenkins(case).get_jenkins_logs("job").status == "FAILURE"
    assert FakeJenkins(case).original_status == "SUCCESS"


def test_fake_github_matches_real_tool_shape_and_limits():
    commits = FakeGitHub(make_case()).get_latest_commits("repo", count=10)
    assert [c["sha"] for c in commits] == [OTHER, CULPRIT]
    assert set(commits[0]) == {"sha", "message", "author", "date", "files"}
    assert commits[0]["files"][0]["patch"].endswith("...")
    assert len(commits[0]["files"][0]["patch"]) < 5000


def test_fake_github_respects_count():
    assert len(FakeGitHub(make_case()).get_latest_commits(count=1)) == 1


# ---------- scoring ----------

def test_all_correct():
    r = score_case(make_case(), state(), raw_culprit_sha=CULPRIT[:7])
    assert (r.category_ok, r.key_error_ok, r.culprit_ok, r.fix_files_hit) == (True, True, True, True)
    assert r.abstain_ok is None and not r.hallucinated_sha


def test_wrong_culprit_and_category():
    r = score_case(make_case(), state(category="infra", culprit=OTHER), raw_culprit_sha=OTHER)
    assert r.category_ok is False and r.culprit_ok is False and not r.hallucinated_sha


def test_hallucinated_sha_is_caught_from_raw_answer():
    # The node's guard turns an unknown SHA into null; the raw answer still counts.
    r = score_case(make_case(), state(culprit=None), raw_culprit_sha="deadbeef")
    assert r.hallucinated_sha and r.culprit_ok is False


def test_abstain_case_scored_on_null_culprit():
    case = make_case(failure_class="oom", key_error_contains="cannot find symbol", culprit_sha=None,
                     fix_sha=None, fix_files=[], should_abstain=True)
    good = score_case(case, state(category="infra", culprit=None), raw_culprit_sha=None)
    bad = score_case(case, state(category="infra", culprit=CULPRIT), raw_culprit_sha=CULPRIT)
    assert good.abstain_ok and good.culprit_ok and good.fix_files_hit is None
    assert bad.abstain_ok is False and bad.culprit_ok is False


def test_fix_file_missed():
    st = state(fix_text="Rebuild the project")
    st["analysis"]["error_file"] = None
    assert score_case(make_case(), st, CULPRIT).fix_files_hit is False


def test_fix_file_named_by_analysis_counts():
    st = state(fix_text="Rebuild the project")  # analysis.error_file is FooTest.java
    assert score_case(make_case(), st, CULPRIT).fix_files_hit is True


def test_crashed_run_scores_nothing():
    r = score_case(make_case(), {}, raw_culprit_sha=None)
    assert r.category_ok is None and r.culprit_ok is None


def test_summarize_counts_only_applicable_scores():
    results = [score_case(make_case(), state(), CULPRIT),
               score_case(make_case(), state(culprit=OTHER), OTHER)]
    s = summarize(results)
    assert s["culprit"] == {"ok": 1, "n": 2, "pct": 50.0}
    assert s["abstain"]["n"] == 0 and s["hallucinated_shas"] == 0


@pytest.mark.parametrize("key_line", ["  [ERROR]   CANNOT   find symbol ", "cannot find symbol: method x"])
def test_key_error_match_ignores_case_and_spacing(key_line):
    assert score_case(make_case(), state(key_line=key_line), CULPRIT).key_error_ok


# ---------- repeats ----------

def attempts(*states, case=None):
    case = case or make_case()
    out = []
    for i, (st, raw) in enumerate(states, 1):
        r = score_case(case, st, raw)
        r.attempt = i
        out.append(r)
    return out


def test_repeat_scores_are_pooled_over_attempts():
    results = attempts((state(), CULPRIT), (state(culprit=OTHER), OTHER), (state(), CULPRIT))
    s = summarize(results)
    assert s["cases"] == 1 and s["runs"] == 3 and s["repeat"] == 3
    assert s["culprit"] == {"ok": 2, "n": 3, "pct": 66.7}


def test_unstable_case_reports_what_flipped():
    results = attempts((state(), CULPRIT), (state(category="infra", culprit=OTHER), OTHER))
    flips = unstable_cases(results)["case_x"]
    assert any(f.startswith("category:") and "code_bug" in f and "infra" in f for f in flips)
    assert any(f.startswith("culprit:") for f in flips)
    assert summarize(results)["unstable_cases"] == ["case_x"]


def test_stable_case_is_not_flagged():
    results = attempts((state(), CULPRIT), (state(), CULPRIT), (state(), CULPRIT))
    assert unstable_cases(results) == {}


def test_single_attempt_is_never_unstable():
    assert unstable_cases(attempts((state(), CULPRIT))) == {}


def test_report_shows_fractions_and_unstable_section(tmp_path):
    results = attempts((state(), CULPRIT), (state(culprit=OTHER), OTHER), (state(), CULPRIT))
    text = write_report(results, tmp_path, {"analyze": "m"}).read_text()
    assert "1 cases × 3 runs = 3 runs" in text
    assert "2/3 ⚠️" in text
    assert "## Unstable cases" in text and "**case_x**" in text
    assert "attempt 2" in text and "attempt 1" not in text  # details for failed attempts only
    assert list(tmp_path.glob("run_*.json"))


def test_report_single_run_keeps_simple_marks(tmp_path):
    text = write_report(attempts((state(), CULPRIT)), tmp_path, {"analyze": "m"}).read_text()
    case_row = next(line for line in text.splitlines() if line.startswith("| case_x"))
    assert "✅" in case_row and "/1" not in case_row
    assert "## Unstable cases" not in text


# ---- commit window anchoring ----------------------------------------------

def test_fake_jenkins_reports_built_sha_from_meta():
    case = make_case()
    case.meta["built_sha"] = OTHER
    assert FakeJenkins(case).get_jenkins_logs("job").commit_sha == OTHER


def test_fake_github_starts_window_at_requested_sha():
    gh = FakeGitHub(make_case())
    assert [c["sha"] for c in gh.get_latest_commits(sha=CULPRIT[:7])] == [CULPRIT]
    assert gh.requested_shas == [CULPRIT[:7]]


def test_fake_github_rejects_unknown_sha_like_github():
    from ci_triage_agent.errors import GitHubError

    with pytest.raises(GitHubError, match="No commit found"):
        FakeGitHub(make_case()).get_latest_commits(sha="deadbeef")


def test_commit_window_is_reported():
    st = state()
    st["commit_window"] = "built_sha"
    r = score_case(make_case(), st, CULPRIT)
    assert r.commit_window == "built_sha"
    assert summarize([r])["anchored_windows"] == 1
