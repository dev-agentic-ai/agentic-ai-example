"""Tests for repair/nodes.py: each node and router on its own (the full loop is tested in step 6b).

Git is real (a tiny repo whose culprit commit breaks an assertion, like build_17);
Maven and the model are scripted.
"""

import os
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from ci_triage_agent.config import Settings
from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair.nodes import SUBMIT_ACK, RepairDeps, RepairNodes
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult

from repair_fakes import (BAD_LINE, BRANCH, GOOD_LINE, GREEN, INFRA, MAIN, RED, REPO, SIG, TEST, FakeSandbox,
                          ScriptedLLM, ai, call, expects_john, git, make_student_repo)

SETTINGS = Settings(_env_file=None)


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path):
    mirrors, culprit = make_student_repo(tmp_path)
    return {"mirrors": mirrors, "culprit": culprit, "root": tmp_path / "sandboxes"}


def nodes(world, builds=None, replies=(), clock=None, **sandbox_kw):
    sb = FakeSandbox(world["mirrors"], world["root"], builds=builds, **sandbox_kw)
    llm = ScriptedLLM(replies)
    return RepairNodes(RepairDeps(sandbox=sb, llm=llm, settings=SETTINGS, clock=clock or Clock())), sb, llm


def inputs(world, **overrides):
    return {"repo_name": REPO, "branch": BRANCH, "commit_sha": world["culprit"],
            "culprit": {"sha": world["culprit"], "message": "change expected name"},
            "analysis": {"category": "test_failure"}, "rca": {"root_cause": "r", "suggested_fix": "f"},
            "jenkins_signature": SIG, **overrides}


def prepared(world, n, **overrides):
    state = inputs(world, **overrides)
    state.update(n.prepare_sandbox(state))
    return state


# ---------- prepare_sandbox ----------

def test_prepare_clones_head_and_scopes_the_edit(world):
    n, sb, _ = nodes(world)
    state = prepared(world, n)
    assert state["head_sha"] == world["culprit"]
    assert state["allowed_paths"] == [TEST]                 # the culprit only touched the test
    assert "-" + GOOD_LINE in state["culprit_diff"] and "+" + BAD_LINE in state["culprit_diff"]
    assert state["started_at"] == 100.0 and state["attempts"] == [] and "repair_result" not in state


@pytest.mark.parametrize("overrides, message", [
    ({"repo_name": None}, "missing input"),
    ({"culprit": {}}, "missing input"),
    ({"culprit": {"sha": "0" * 40}}, "couldn't read the culprit commit"),
])
def test_prepare_errors_end_the_run(world, overrides, message):
    n, sb, _ = nodes(world)
    state = prepared(world, n, **overrides)
    assert state["repair_result"]["status"] == "error" and message in state["repair_result"]["reason"]


def test_prepare_sandbox_failure_is_an_error_result(world):
    n, _, _ = nodes(world, prepare_error=SandboxError("No local mirror"))
    state = prepared(world, n)
    assert "couldn't prepare the sandbox: No local mirror" in state["repair_result"]["reason"]


# ---------- reproduce ----------

def test_reproduce_same_error_proceeds_and_warms_the_cache(world):
    n, sb, _ = nodes(world, builds=[RED])
    state = prepared(world, n)
    update = n.reproduce(state)
    assert "repair_result" not in update and update["baseline"]["error_signature"] == SIG
    assert [c[0] for c in sb.calls if c[0] != "prepare"] == ["build", "prefetch"]
    assert sb.calls[1][2] is True                           # baseline is built online


@pytest.mark.parametrize("build, status, reason", [
    (GREEN, "skipped", "doesn't reproduce"),
    (INFRA, "error", "couldn't build"),
])
def test_reproduce_can_stop_the_run(world, build, status, reason):
    n, _, _ = nodes(world, builds=[build])
    update = n.reproduce(prepared(world, n))
    assert update["repair_result"]["status"] == status and reason in update["repair_result"]["reason"]


# ---------- start_attempt / agent / tools ----------

def test_start_attempt_gives_a_fresh_compact_context(world):
    n, _, _ = nodes(world, builds=[RED])
    state = prepared(world, n)
    state.update(n.reproduce(state))
    update = n.start_attempt({**state, "tool_calls": 7, "files_read": [TEST]})
    system, human = update["messages"]
    assert isinstance(system, SystemMessage) and isinstance(human, HumanMessage)
    assert "Attempt 1." in human.content and TEST in human.content and SIG in human.content
    assert (update["attempt"], update["tool_calls"], update["files_read"]) == (1, 0, [])


def test_agent_counts_tokens_and_spots_submit(world, monkeypatch):
    monkeypatch.setenv("REPAIR_MODEL_PRICES",
                       '{"openai:gpt-6.2-sol": {"input_usd_per_mtok": 1, "output_usd_per_mtok": 10}}')
    priced = Settings(_env_file=None)
    sb = FakeSandbox(world["mirrors"], world["root"])
    llm = ScriptedLLM([ai(call("ReadFile", path=TEST)), ai(call("Submit", summary="done"))])
    n = RepairNodes(RepairDeps(sandbox=sb, llm=llm, settings=priced, clock=Clock()))
    first = n.agent({"messages": [HumanMessage("go")], "tokens": 0, "cost_usd": 0.0})
    assert first["pending_summary"] is None and first["tokens"] == 1100
    assert first["cost_usd"] == pytest.approx((1000 * 1 + 100 * 10) / 1e6)
    second = n.agent({**first})
    assert second["pending_summary"] == "done" and second["tokens"] == 2200


def test_agent_model_failure_is_an_error_result(world):
    n, _, _ = nodes(world, replies=[TimeoutError("provider timed out")])
    update = n.agent({"messages": [HumanMessage("go")]})
    assert update["repair_result"]["status"] == "error"
    assert "model call failed: TimeoutError: provider timed out" in update["repair_result"]["reason"]


def test_tools_run_calls_and_acknowledge_submit(world):
    n, _, _ = nodes(world)
    state = prepared(world, n)
    edit_and_submit = ai(call("ReadFile", path=TEST), call("EditFile", path=TEST, old_text=BAD_LINE, new_text=GOOD_LINE),
                         call("Submit", summary="revert"))
    update = n.tools({**state, "messages": [HumanMessage("go"), edit_and_submit], "files_read": [], "tool_calls": 0})
    replies = update["messages"][2:]
    assert all(isinstance(r, ToolMessage) for r in replies)
    assert [r.tool_call_id for r in replies] == [c["id"] for c in edit_and_submit.tool_calls]
    assert replies[0].content.startswith(TEST) and replies[1].content.startswith("OK: edited")
    assert replies[2].content == SUBMIT_ACK
    assert update["files_read"] == [TEST] and update["tool_calls"] == 2   # Submit isn't a tool call
    assert GOOD_LINE in (Path(state["workdir"]) / TEST).read_text()


def test_tool_mistakes_go_back_to_the_model(world):
    n, _, _ = nodes(world)
    state = prepared(world, n)
    msg = ai(call("EditFile", path="Jenkinsfile", old_text="pipeline", new_text="x"))
    update = n.tools({**state, "messages": [msg], "files_read": [], "tool_calls": 0})
    assert update["messages"][-1].content.startswith("ERROR: Jenkinsfile: this file can't be read or edited")


# ---------- guard ----------

def edit(state, old, new):
    path = Path(state["workdir"]) / TEST
    path.write_text(path.read_text().replace(old, new))


def test_clean_patch_is_checkpointed(world):
    n, _, _ = nodes(world)
    state = prepared(world, n)
    edit(state, BAD_LINE, GOOD_LINE)
    update = n.guard({**state, "attempt": 1, "tool_calls": 3, "pending_summary": "revert"})
    attempt = Attempt.model_validate(update["attempts"][0])
    assert attempt.violations == [] and attempt.summary == "revert" and "+" + GOOD_LINE in attempt.diff
    assert update["labels"] == []                       # a revert of the culprit's change: no label
    assert git(Path(state["workdir"]), "log", "-1", "--format=%s") == "repair attempt 1"
    assert update["last_checkpoint"] != state["head_sha"]


def test_bad_patch_is_rolled_back(world):
    n, sb, _ = nodes(world)
    state = prepared(world, n)
    edit(state, "    @Test\n", "    @Disabled\n    @Test\n")
    update = n.guard({**state, "attempt": 1, "tool_calls": 2, "pending_summary": None})
    attempt = Attempt.model_validate(update["attempts"][0])
    assert [v.rule for v in attempt.violations] == ["test_disabled"]
    assert attempt.summary == "(no Submit: tool-call or budget limit)"
    assert "@Disabled" not in (Path(state["workdir"]) / TEST).read_text()   # rolled back
    assert ("rollback", state["head_sha"]) in sb.calls and "last_checkpoint" not in update


# ---------- verify ----------

def guarded(world, n, change=(BAD_LINE, GOOD_LINE)):
    state = prepared(world, n)
    state["baseline"] = RED.model_dump()
    edit(state, *change)
    state.update(n.guard({**state, "attempt": 1, "tool_calls": 1, "pending_summary": "s"}))
    return state


def test_verify_builds_offline_and_records_the_result(world):
    n, sb, _ = nodes(world, builds=expects_john)
    update = n.verify(guarded(world, n))
    assert Attempt.model_validate(update["attempts"][-1]).build.passed
    assert sb.calls[-1][0] == "build" and sb.calls[-1][2] is False
    assert not any(c[0] == "prefetch" for c in sb.calls)


def test_pom_change_is_prefetched_before_the_offline_build(world):
    n, sb, _ = nodes(world, builds=[GREEN])
    state = prepared(world, n)
    pom = Path(state["workdir"]) / "pom.xml"
    pom.write_text(pom.read_text().replace("<dependencies>", "<dependencies>\n    <!-- x -->"))
    update = n.verify({**state, "attempts": [Attempt(number=1).model_dump()]})
    assert [c[0] for c in sb.calls[1:]] == ["prefetch", "build"]
    assert Attempt.model_validate(update["attempts"][-1]).build.passed


def test_failed_prefetch_is_the_result_without_building(world):
    missing = BuildResult(passed=False, exit_code=1, error_signature="dependency:x:y:jar:9")
    n, sb, _ = nodes(world, prefetch=missing)
    state = prepared(world, n)
    (Path(state["workdir"]) / "pom.xml").write_text("<project><x/></project>\n")
    update = n.verify({**state, "attempts": [Attempt(number=1).model_dump()]})
    assert Attempt.model_validate(update["attempts"][-1]).build.error_signature == "dependency:x:y:jar:9"
    assert not any(c[0] == "build" for c in sb.calls)


def test_offline_cache_miss_warms_from_the_culprits_parent_once(world):
    n, sb, _ = nodes(world, builds=[INFRA, RED, GREEN])
    update = n.verify(guarded(world, n))
    assert update["warmed_from_parent"] is True
    assert ("prepare", world["culprit"] + "^") in sb.calls
    builds = [c for c in sb.calls if c[0] == "build"]
    assert [online for *_, online in builds] == [False, True, False]   # parent online, patch offline
    assert Attempt.model_validate(update["attempts"][-1]).build.passed
    assert len(sb.cleaned) == 1                                        # the parent clone is removed


def test_cache_fallback_runs_only_once(world):
    n, sb, _ = nodes(world, builds=[INFRA])
    update = n.verify({**guarded(world, n), "warmed_from_parent": True})
    assert Attempt.model_validate(update["attempts"][-1]).build.infra_error
    assert not any(c == ("prepare", world["culprit"] + "^") for c in sb.calls)


# ---------- finish ----------

def test_finish_fixed_keeps_the_sandbox_for_the_pr(world):
    n, sb, _ = nodes(world, builds=expects_john, clock=Clock(130.0))
    state = guarded(world, n)
    state.update(n.verify(state))
    result = RepairResult.model_validate(n.finish({**state, "started_at": 100.0})["repair_result"])
    assert result.status == "fixed" and result.files_changed == [TEST] and "+" + GOOD_LINE in result.diff
    assert result.seconds == 30.0 and result.reasoning == "s" and sb.cleaned == []


def test_finish_not_fixed_cleans_up(world):
    n, sb, _ = nodes(world, builds=[RED, RED])
    state = guarded(world, n)
    state.update(n.verify(state))
    state.update(n.start_attempt(state))
    state.update(n.guard({**state, "pending_summary": "same again"}))
    state.update(n.verify(state))
    result = RepairResult.model_validate(n.finish(state)["repair_result"])
    assert result.status == "not_fixed" and "same error twice" in result.reason
    assert result.diff == "" and sb.cleaned == [state["workdir"]]


def test_finish_keeps_an_early_decision(world):
    n, sb, _ = nodes(world, builds=[GREEN])
    state = prepared(world, n)
    state.update(n.reproduce(state))
    result = RepairResult.model_validate(n.finish(state)["repair_result"])
    assert result.status == "skipped" and result.baseline.passed and sb.cleaned == [state["workdir"]]


# ---------- routers ----------

def test_routers(world):
    n, _, _ = nodes(world)
    with_calls = {"messages": [ai(call("ReadFile", path=TEST))]}
    assert n.route_after_agent(with_calls) == "tools"
    assert n.route_after_agent({"messages": [ai()]}) == "guard"            # no tool call: judge what's there
    assert n.route_after_agent({"repair_result": {"status": "error"}}) == "finish"
    assert n.route_after_tools({"pending_summary": "x", "tool_calls": 1}) == "guard"
    assert n.route_after_tools({"pending_summary": None, "tool_calls": 15}) == "guard"
    assert n.route_after_tools({"pending_summary": None, "tool_calls": 3, "started_at": 100.0}) == "agent"
    assert n.route_after_tools({"pending_summary": None, "tool_calls": 3, "tokens": 10**6}) == "guard"
    assert RepairNodes.route_after_setup({"repair_result": {}}) == "next"   # empty dict: nothing decided
    assert RepairNodes.route_after_setup({"repair_result": {"status": "x"}}) == "finish"


def test_prepare_works_when_the_sandbox_folder_is_reached_through_a_symlink(world, tmp_path):
    """Regression: on macOS mkdtemp returns /var/..., which is really /private/var/..."""
    real = tmp_path / "private-sandboxes"
    real.mkdir()
    link = tmp_path / "linked-sandboxes"
    os.symlink(real, link)
    n, _, _ = nodes({**world, "root": link})
    state = prepared(world, n)
    assert "repair_result" not in state and state["allowed_paths"] == [TEST]
    assert state["workdir"].startswith(str(link))           # the unresolved path, as on macOS
