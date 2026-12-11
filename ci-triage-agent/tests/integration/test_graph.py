"""End-to-end graph tests with Jenkins, GitHub, SMTP and all three LLMs faked."""

from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from ci_triage_agent.agent import models, nodes
from ci_triage_agent.agent.graph import build_graph
from ci_triage_agent.agent.schema_type import Correlation, FixProposal, LogAnalysis
from ci_triage_agent.repair.graph import RepairRun
from ci_triage_agent.tools import JenkinsBuild

SHA = "c" * 40
COMMITS = [{"sha": SHA, "message": "Refactor totals", "author": "Dev", "date": "", "files": []}]
CONFIDENT = LogAnalysis(
    category="code_bug",
    error_summary="NPE in OrderService",
    key_error_line="NullPointerException at OrderService.java:42",
    confidence=0.9,
)
UNSURE = CONFIDENT.model_copy(update={"confidence": 0.3})
FIX = FixProposal(root_cause="Null discount", suggested_fix="Add null check", needs_human_review=False)


class FakeLLM:
    def __init__(self, *results):
        self._results = list(results)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        return self._results.pop(0) if len(self._results) > 1 else self._results[0]


@pytest.fixture
def world(monkeypatch):
    """Patch every external dependency and expose what happened."""
    w = SimpleNamespace(
        status="FAILURE",
        truncated=False,
        windows=[],
        emails=[],
        analyze=FakeLLM(CONFIDENT),
        correlate=FakeLLM(Correlation(culprit_sha=SHA, reasoning="same file", confidence=0.8)),
        fix=FakeLLM(FIX),
        later_green=None,        # build number of a later green build, or an exception to raise
        repairs=[],              # inputs passed to the repair runner
        repair_result=None,      # what the fake repair runner returns
        repair_workdir=None,     # sandbox path the fake runner reports (set for "fixed + PR")
        pr_requests=[],          # PrRequests passed to the PR step
        pr_outcome=None,         # what the fake PR step returns
    )

    def fake_logs(job, build=None, max_lines=200):
        w.windows.append(max_lines)
        return JenkinsBuild(job, 42, w.status, "http://j/42", "boom", w.truncated)

    def fake_send(subject, body, recipient=None):
        w.emails.append((subject, body, recipient))
        return recipient or "oncall@test"

    monkeypatch.setattr(nodes, "get_jenkins_logs", fake_logs)
    monkeypatch.setattr(nodes, "get_latest_commits", lambda repo=None, count=10: COMMITS)
    monkeypatch.setattr(nodes, "send_rca_email", fake_send)
    monkeypatch.setattr(models, "analyze_llm", lambda: w.analyze)
    monkeypatch.setattr(models, "correlate_llm", lambda: w.correlate)
    monkeypatch.setattr(models, "fix_llm", lambda: w.fix)

    def fake_later_green(job, build, branch):
        if isinstance(w.later_green, Exception):
            raise w.later_green
        return w.later_green

    def fake_repair(inputs, metadata=None):
        w.repairs.append(inputs)
        return RepairRun(w.repair_result, w.repair_workdir)

    def fake_pr(request):
        w.pr_requests.append(request)
        return w.pr_outcome

    monkeypatch.setattr(nodes, "later_green_build", fake_later_green)
    monkeypatch.setattr(nodes, "run_repair_default", fake_repair)
    monkeypatch.setattr(nodes, "open_draft_pr", fake_pr)
    return w


@pytest.fixture
def app():
    return build_graph(checkpointer=MemorySaver())


CFG = {"configurable": {"thread_id": "test"}}
INPUT = {"job_name": "shop-build", "build_number": None, "repo_name": "acme/shop", "recipient_email": None}


def test_pauses_for_approval_then_sends_once(app, world):
    app.invoke(INPUT, CFG)

    assert app.get_state(CFG).next == ("human_approval",)
    assert world.emails == []  # nothing is sent before approval

    app.invoke(Command(resume="approve"), CFG)

    assert len(world.emails) == 1
    subject, body, _ = world.emails[0]
    assert "shop-build #42" in subject
    assert SHA[:10] in body
    final = app.get_state(CFG).values
    assert final["email_sent"] is True
    assert final["correlation"]["culprit_sha"] == SHA


def test_rejection_sends_nothing(app, world):
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume="reject"), CFG)

    assert world.emails == []
    assert app.get_state(CFG).values["approved"] is False
    assert app.get_state(CFG).next == ()


@pytest.mark.parametrize("status", ["SUCCESS", "IN_PROGRESS", "ABORTED"])
def test_non_failed_build_skips_everything(app, world, status):
    world.status = status
    app.invoke(INPUT, CFG)

    assert app.get_state(CFG).next == ()
    assert world.analyze.calls == world.correlate.calls == world.fix.calls == 0
    assert world.emails == []


def test_low_confidence_widens_log_window(app, world):
    world.truncated = True
    world.analyze = FakeLLM(UNSURE, CONFIDENT)  # unsure first, confident second
    app.invoke(INPUT, CFG)

    assert world.windows == list(nodes.LOG_WINDOWS[:2])
    assert world.analyze.calls == 2
    assert app.get_state(CFG).next == ("human_approval",)


def test_low_confidence_retries_are_bounded(app, world):
    world.truncated = True
    world.analyze = FakeLLM(UNSURE)  # never confident
    app.invoke(INPUT, CFG)

    assert world.windows == list(nodes.LOG_WINDOWS)
    assert world.analyze.calls == 3
    assert app.get_state(CFG).next == ("human_approval",)


def test_hallucinated_sha_is_dropped_before_email(app, world):
    world.correlate = FakeLLM(Correlation(culprit_sha="f" * 40, reasoning="guess", confidence=0.9))
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume="approve"), CFG)

    assert app.get_state(CFG).values["correlation"]["culprit_sha"] is None
    assert "No commit could be tied" in world.emails[0][1]



# ---- Repair Agent wiring (step 9) -------------------------------------------
from ci_triage_agent.errors import JenkinsError
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts

PATCH = "--- a/OrderService.java\n+++ b/OrderService.java\n+if (discount == null) return total;"
FIXED = RepairResult(
    status="fixed", reason="verified in the sandbox on attempt 1: 12 tests ran", diff=PATCH,
    files_changed=["src/main/java/OrderService.java"], allowed_paths=["src/main/java/OrderService.java"],
    baseline=BuildResult(passed=False, exit_code=1, error_signature="tests:OrderServiceTest#total"),
    final_build=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=12)),
    attempts=[Attempt(number=1, summary="null check")], tokens=6000, seconds=30.0)


def interrupt_payload(app):
    return app.get_state(CFG).tasks[0].interrupts[0].value


def test_reviewer_is_offered_repair_when_eligible(app, world):
    app.invoke(INPUT, CFG)
    review = interrupt_payload(app)
    assert review["repair_eligible"] is True and review["actions"] == ["reject", "email", "repair"]


def test_repair_then_email_with_the_verified_patch(app, world):
    world.repair_result = FIXED
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "repair"}), CFG)

    assert len(world.repairs) == 1
    sent = world.repairs[0]
    assert sent["repo_name"] == "acme/shop" and sent["culprit"]["sha"] == SHA and sent["rca"]["root_cause"]
    final = app.get_state(CFG).values
    assert final["repair_result"]["status"] == "fixed" and final["approved"] is True
    body = world.emails[0][1]
    assert "REPAIR ATTEMPT" in body and "+if (discount == null) return total;" in body


def test_email_only_never_runs_a_repair(app, world):
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "email"}), CFG)
    assert world.repairs == [] and "REPAIR ATTEMPT" not in world.emails[0][1]


def test_repair_answer_is_ignored_when_repair_was_not_offered(app, world):
    world.later_green = 50                      # someone already fixed it
    app.invoke(INPUT, CFG)
    review = interrupt_payload(app)
    assert review["actions"] == ["reject", "email"] and "#50" in review["repair_eligible_reason"]

    app.invoke(Command(resume={"action": "repair"}), CFG)
    assert world.repairs == [] and len(world.emails) == 1          # downgraded to email


def test_jenkins_down_keeps_repair_available(app, world):
    world.later_green = JenkinsError("Could not reach Jenkins server")
    app.invoke(INPUT, CFG)
    assert interrupt_payload(app)["repair_eligible"] is True


def test_repair_can_be_turned_off(app, world, monkeypatch):
    monkeypatch.setenv("REPAIR_ENABLED", "false")
    app.invoke(INPUT, CFG)
    review = interrupt_payload(app)
    assert review["actions"] == ["reject", "email"] and "REPAIR_ENABLED" in review["repair_eligible_reason"]


def test_failed_repair_still_sends_the_rca(app, world):
    world.repair_result = RepairResult(status="error", reason="model call failed: TimeoutError")
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "repair"}), CFG)
    body = world.emails[0][1]
    assert "ROOT CAUSE" in body and "Status:    error: model call failed" in body


# ---- draft PR (step 10) -----------------------------------------------------
from ci_triage_agent.repair.pr import PrOutcome


@pytest.fixture
def kept_sandbox(world, tmp_path):
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    world.repair_result, world.repair_workdir = FIXED, str(sandbox)
    return sandbox


def test_fixed_repair_opens_a_pr_then_emails_its_link(app, world, kept_sandbox):
    world.pr_outcome = PrOutcome(url="https://github.com/acme/shop/pull/7", number=7, branch="ci-triage/x",
                                 created=True, draft=True)
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "repair"}), CFG)

    request = world.pr_requests[0]
    assert request.repo == "acme/shop" and request.workdir == str(kept_sandbox) and request.result.status == "fixed"
    final = app.get_state(CFG).values
    assert final["pr"]["url"].endswith("/pull/7") and final["repair_workdir"] is None
    assert not kept_sandbox.exists()                                # always removed after the PR step
    body = world.emails[0][1]
    assert "Draft PR:  https://github.com/acme/shop/pull/7 (draft)" in body
    assert "Verified patch (also in the draft PR):" in body


def test_no_pr_when_a_later_build_passed_during_the_repair(app, world, kept_sandbox, monkeypatch):
    app.invoke(INPUT, CFG)                                          # eligible: no later green build yet
    world.later_green = 43                                          # ...but one passes while repairing
    app.invoke(Command(resume={"action": "repair"}), CFG)
    assert world.pr_requests == [] and not kept_sandbox.exists()
    assert "not opened (build #43 on this job passed while the repair ran)" in world.emails[0][1]


def test_pr_failure_still_sends_the_email_and_cleans_up(app, world, kept_sandbox):
    world.pr_outcome = PrOutcome(error="GitHub API error (403): Resource not accessible")
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "repair"}), CFG)
    assert "Draft PR:  not opened (GitHub API error (403)" in world.emails[0][1]
    assert not kept_sandbox.exists()


def test_without_a_kept_sandbox_there_is_no_pr_step(app, world):
    world.repair_result = FIXED                                     # fixed, but no token: nothing kept
    app.invoke(INPUT, CFG)
    app.invoke(Command(resume={"action": "repair"}), CFG)
    assert world.pr_requests == []
    assert "Draft PR:  not opened (GITHUB_PR_TOKEN isn't set)" in world.emails[0][1]
