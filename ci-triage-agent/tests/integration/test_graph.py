"""End-to-end graph tests with Jenkins, GitHub, SMTP and all three LLMs faked."""

from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from ci_triage_agent.agent import models, nodes
from ci_triage_agent.agent.graph import build_graph
from ci_triage_agent.agent.schema_type import Correlation, FixProposal, LogAnalysis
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
