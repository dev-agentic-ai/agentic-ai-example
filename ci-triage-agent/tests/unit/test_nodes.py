from types import SimpleNamespace

import pytest
from ci_triage_agent.agent import models, nodes
from ci_triage_agent.agent.schema_type import Correlation
from ci_triage_agent.tools import JenkinsBuild

SHA_A = "a" * 40
SHA_B = "b" * 40
COMMITS = [
    {"sha": SHA_A, "message": "one", "author": "x", "files": []},
    {"sha": SHA_B, "message": "two", "author": "y", "files": []},
]
ANALYSIS = {
    "category": "code_bug",
    "error_summary": "NPE",
    "key_error_line": "NullPointerException",
    "error_file": None,
    "confidence": 0.9,
}


class FakeLLM:
    def __init__(self, *results):
        self._results = list(results)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        return self._results.pop(0) if len(self._results) > 1 else self._results[0]


# ---- _resolve_sha ----------------------------------------------------------
def test_resolve_sha_exact_and_prefix():
    assert nodes._resolve_sha(SHA_A, COMMITS) == SHA_A
    assert nodes._resolve_sha(SHA_B[:8], COMMITS) == SHA_B


@pytest.mark.parametrize("value", [None, "", "deadbeef" * 5, "aaaa"])  # unknown, or prefix < 7 chars
def test_resolve_sha_rejects_unknown(value):
    assert nodes._resolve_sha(value, COMMITS) is None


# ---- routing ---------------------------------------------------------------
@pytest.mark.parametrize(
    "status, expected",
    [
        ("FAILURE", "build_failed"),
        ("UNSTABLE", "build_failed"),
        ("SUCCESS", "nothing_to_triage"),
        ("IN_PROGRESS", "nothing_to_triage"),
        ("ABORTED", "nothing_to_triage"),
    ],
)
def test_route_after_fetch_logs(status, expected):
    assert nodes.route_after_fetch_logs({"build_status": status}) == expected

@pytest.mark.parametrize("category", ["infra", "flaky"])
def test_correlate_skips_llm_for_no_culprit_categories(monkeypatch, category):
    def llm_must_not_be_called():
        raise AssertionError("correlate LLM should not be called")

    monkeypatch.setattr(models, "correlate_llm", llm_must_not_be_called)
    state = {
        "analysis": {"category": category, "error_summary": "", "key_error_line": "", "confidence": 0.9},
        "commits": [{"sha": "a" * 40, "message": "m", "author": "x", "date": "", "files": []}],
    }
    result = nodes.correlate_commits(state)["correlation"]
    assert result["culprit_sha"] is None
    assert category in result["reasoning"]


@pytest.mark.parametrize(
    "confidence, truncated, attempts, expected",
    [
        (0.9, True, 1, "confident"),  # confident
        (0.3, False, 1, "confident"),  # low, but the whole log was already shown
        (0.3, True, 1, "low_confidence"),  # low and truncated: widen
        (0.3, True, 2, "low_confidence"),
        (0.3, True, 3, "confident"),  # out of windows
    ],
)
def test_route_after_analysis(confidence, truncated, attempts, expected):
    state = {"analysis": {**ANALYSIS, "confidence": confidence}, "log_truncated": truncated, "log_attempts": attempts}
    assert nodes.route_after_analysis(state) == expected


def test_route_after_approval():
    assert nodes.route_after_approval({"approved": True}) == "approved"
    assert nodes.route_after_approval({"approved": False}) == "rejected"
    assert nodes.route_after_approval({}) == "rejected"


# ---- fetch_logs ------------------------------------------------------------
def test_fetch_logs_widens_window_and_redacts(monkeypatch):
    windows = []

    def fake_logs(job, build=None, max_lines=200):
        windows.append(max_lines)
        return JenkinsBuild(job, 7, "FAILURE", "http://j/7", "password=hunter2\nboom", True)

    monkeypatch.setattr(nodes, "get_jenkins_logs", fake_logs)

    first = nodes.fetch_logs({"job_name": "shop"})
    second = nodes.fetch_logs({"job_name": "shop", "log_attempts": 1})
    nodes.fetch_logs({"job_name": "shop", "log_attempts": 99})

    assert windows == list(nodes.LOG_WINDOWS)
    assert "hunter2" not in first["raw_log"]
    assert first["build_number"] == 7 and second["build_status"] == "FAILURE"


# ---- correlate_commits -----------------------------------------------------
def _run_correlate(monkeypatch, llm_result, commits=COMMITS):
    monkeypatch.setattr(models, "correlate_llm", lambda: FakeLLM(llm_result))
    return nodes.correlate_commits({"analysis": ANALYSIS, "commits": commits})["correlation"]


def test_correlate_keeps_valid_sha(monkeypatch):
    out = _run_correlate(monkeypatch, Correlation(culprit_sha=SHA_A, reasoning="r", confidence=0.8))
    assert out["culprit_sha"] == SHA_A


def test_correlate_discards_hallucinated_sha(monkeypatch):
    out = _run_correlate(monkeypatch, Correlation(culprit_sha="f" * 40, reasoning="r", confidence=0.8))
    assert out["culprit_sha"] is None
    assert "unknown SHA" in out["reasoning"]


def test_correlate_skips_llm_without_commits(monkeypatch):
    llm = FakeLLM(Correlation(culprit_sha=None, reasoning="", confidence=0))
    monkeypatch.setattr(models, "correlate_llm", lambda: llm)
    out = nodes.correlate_commits({"analysis": ANALYSIS, "commits": []})["correlation"]
    assert out["culprit_sha"] is None
    assert llm.calls == []


# ---- send_email ------------------------------------------------------------
def test_send_email_is_idempotent(monkeypatch):
    sent = SimpleNamespace(count=0)

    def fake_send(*args, **kwargs):
        sent.count += 1
        return "oncall@test"

    monkeypatch.setattr(nodes, "send_rca_email", fake_send)
    assert nodes.send_email({"email_sent": True}) == {}
    assert sent.count == 0


# ---- commit window anchored to the built SHA --------------------------------
def test_fetch_logs_passes_on_the_built_commit(monkeypatch):
    def fake_logs(job, build=None, max_lines=200):
        return JenkinsBuild(job, 7, "FAILURE", "http://j/7", "boom", False, commit_sha=SHA_B)

    monkeypatch.setattr(nodes, "get_jenkins_logs", fake_logs)
    assert nodes.fetch_logs({"job_name": "shop"})["commit_sha"] == SHA_B


def test_fetch_commits_starts_at_the_built_commit(monkeypatch):
    calls = []

    def fake_commits(repo=None, count=10, sha=None):
        calls.append(sha)
        return COMMITS

    monkeypatch.setattr(nodes, "get_latest_commits", fake_commits)
    out = nodes.fetch_commits({"repo_name": "acme/shop", "commit_sha": SHA_B})
    assert calls == [SHA_B]
    assert out == {"commits": COMMITS, "commit_window": "built_sha"}


def test_fetch_commits_falls_back_when_github_does_not_know_the_sha(monkeypatch):
    from ci_triage_agent.errors import GitHubError

    calls = []

    def fake_commits(repo=None, count=10, sha=None):
        calls.append(sha)
        if sha:
            raise GitHubError("GitHub API error (422): No commit found for SHA")
        return COMMITS

    monkeypatch.setattr(nodes, "get_latest_commits", fake_commits)
    out = nodes.fetch_commits({"repo_name": "acme/shop", "commit_sha": SHA_B})
    assert calls == [SHA_B, None]
    assert out["commit_window"] == "latest_fallback" and out["commits"] == COMMITS


def test_fetch_commits_uses_latest_when_jenkins_recorded_no_sha(monkeypatch):
    calls = []

    def fake_commits(repo=None, count=10, sha=None):
        calls.append(sha)
        return COMMITS

    monkeypatch.setattr(nodes, "get_latest_commits", fake_commits)
    out = nodes.fetch_commits({"repo_name": "acme/shop"})
    assert calls == [None] and out["commit_window"] == "latest"


def test_fetch_commits_does_not_hide_other_github_failures(monkeypatch):
    from ci_triage_agent.errors import GitHubError

    def always_fails(repo=None, count=10, sha=None):
        raise GitHubError("GitHub API error (401): Bad credentials")

    monkeypatch.setattr(nodes, "get_latest_commits", always_fails)
    with pytest.raises(GitHubError, match="Bad credentials"):
        nodes.fetch_commits({"repo_name": "acme/shop", "commit_sha": SHA_B})


# ---- Repair Agent wiring (step 9) -------------------------------------------
from ci_triage_agent.repair.schema import RepairResult


@pytest.mark.parametrize("decision, action", [
    ({"action": "repair"}, "repair"),
    ({"action": "EMAIL "}, "email"),
    ({"action": "deploy"}, "reject"),      # unknown -> safe default
    ({}, "reject"),
    ("approve", "email"),                  # the old strings still work
    ("yes", "email"),
    ("y", "email"),
    ("reject", "reject"),
    ("repair", "repair"),
    ("maybe", "reject"),
    (None, "reject"),
])
def test_parse_action(decision, action):
    assert nodes.parse_action(decision) == action


@pytest.mark.parametrize("state, route", [
    ({"action": "email"}, "approved"),
    ({"action": "reject"}, "rejected"),
    ({"action": "repair", "repair_eligible": True}, "repair"),
    ({"action": "repair", "repair_eligible": False}, "approved"),   # not offered: email instead
    ({"action": "repair"}, "approved"),
])
def test_route_after_approval_with_actions(state, route):
    assert nodes.route_after_approval(state) == route


def test_repair_inputs_map_the_triage_state(monkeypatch):
    log = ("[ERROR] Failures:\n[ERROR]   StudentControllerTest.getById:64 expected:<Birudeo> but was:<John>\n")
    state = {"repo_name": None, "branch": "eval/test-01", "commit_sha": SHA_B, "raw_log": log,
             "analysis": ANALYSIS, "commits": COMMITS, "correlation": {"culprit_sha": SHA_A},
             "fix": {"root_cause": "rc", "suggested_fix": "sf"}}
    inputs = nodes.repair_inputs(state)
    assert inputs["repo_name"] == "acme/shop"                        # GITHUB_DEFAULT_REPO fallback
    assert inputs["culprit"] == {"sha": SHA_A, "message": "one", "author": "x", "date": None}
    assert inputs["branch"] == "eval/test-01" and inputs["commit_sha"] == SHA_B
    assert inputs["rca"]["root_cause"] == "rc" and inputs["category"] == "code_bug"
    assert inputs["jenkins_signature"] == "tests:StudentControllerTest#getById"


def test_attempt_repair_never_raises(monkeypatch):
    def broken(inputs, metadata=None):
        raise RuntimeError("docker exploded")

    monkeypatch.setattr(nodes, "run_repair_default", broken)
    update = nodes.attempt_repair({"analysis": ANALYSIS, "commits": COMMITS, "correlation": {"culprit_sha": SHA_A}})
    result = RepairResult.model_validate(update["repair_result"])
    assert result.status == "error" and "docker exploded" in result.reason


def test_check_repair_eligible_node_uses_the_patchable_jenkins_lookup(monkeypatch):
    asked = []
    monkeypatch.setattr(nodes, "later_green_build", lambda job, build, branch: asked.append(branch) or None)
    state = {"job_name": "j", "build_number": 7, "branch": "main", "analysis": ANALYSIS,
             "correlation": {"culprit_sha": SHA_A}}
    assert nodes.check_repair_eligible(state) == {"repair_eligible": True, "repair_eligible_reason": "eligible"}
    assert asked == ["main"]


def test_fetch_logs_stores_the_branch(monkeypatch):
    build = JenkinsBuild("j", 7, "FAILURE", "u", "log", False, commit_sha=SHA_A, branch="eval/x")
    monkeypatch.setattr(nodes, "get_jenkins_logs", lambda *a, **k: build)
    assert nodes.fetch_logs({"job_name": "j"})["branch"] == "eval/x"
