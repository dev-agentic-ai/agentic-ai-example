"""Full-loop tests of the repair subgraph (repair/graph.py).

The real LangGraph graph runs end to end on a real git repo whose culprit commit
breaks an assertion (like build_17). Only Maven (FakeSandbox) and the model
(ScriptedLLM) are scripted, so each test reads like a story of one repair run.
"""

from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.repair.graph import build_repair_graph, recursion_limit_for, run_repair
from ci_triage_agent.repair.guardrails import LABEL_TEST_EXPECTATION
from ci_triage_agent.repair.nodes import RepairDeps
from ci_triage_agent.repair.schema import BuildResult, RepairResult, TestCounts

from repair_fakes import (BAD_LINE, BRANCH, GOOD_LINE, GREEN, INFRA, RED, REPO, SIG, TEST, FakeSandbox, ScriptedLLM,
                          ai, call, expects_john, fix_turns, make_student_repo)


def line(name: str) -> str:
    return GOOD_LINE.replace("John", name)


def red(signature: str) -> BuildResult:
    return BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1), error_signature=signature)


@pytest.fixture
def world(tmp_path):
    mirrors, culprit = make_student_repo(tmp_path)
    return {"mirrors": mirrors, "culprit": culprit, "root": tmp_path / "sandboxes"}


def inputs(world):
    return {"repo_name": REPO, "branch": BRANCH, "commit_sha": world["culprit"],
            "culprit": {"sha": world["culprit"], "message": "change expected name"},
            "analysis": {"category": "test_failure", "error_summary": "getById fails"},
            "rca": {"root_cause": "The culprit changed the expected name.", "suggested_fix": "Revert it."},
            "jenkins_signature": SIG}


def run(world, replies, builds, settings=None, sandbox_cls=FakeSandbox, **sandbox_kw):
    sb = sandbox_cls(world["mirrors"], world["root"], builds=builds, **sandbox_kw)
    llm = ScriptedLLM(replies)
    deps = RepairDeps(sandbox=sb, llm=llm, settings=settings or Settings(_env_file=None))
    repair = run_repair(deps, inputs(world))
    assert (repair.workdir is not None) == (repair.result.status == "fixed")   # who owns the sandbox
    if repair.workdir:
        assert Path(repair.workdir).is_dir() and repair.workdir not in sb.cleaned
    return repair.result, sb, llm


def edit_turns(old, new, summary):
    return [ai(call("ReadFile", path=TEST)), ai(call("EditFile", path=TEST, old_text=old, new_text=new)),
            ai(call("Submit", summary=summary))]


# ---------- success ----------

def test_fixed_on_the_first_attempt(world):
    result, sb, llm = run(world, fix_turns(), builds=expects_john)
    assert result.status == "fixed" and "attempt 1" in result.reason
    assert result.files_changed == [TEST] and "-" + BAD_LINE in result.diff and "+" + GOOD_LINE in result.diff
    assert result.allowed_paths == [TEST]
    [relation] = result.culprit_relations                       # computed from the real diffs
    assert (relation.path, relation.kind, relation.assertion) == (TEST, "restores", True)
    assert result.labels == []                    # reverting the culprit's own change needs no label
    assert result.reasoning == "revert the name"
    assert len(result.attempts) == 1 and result.baseline.error_signature == SIG
    assert sb.cleaned == []                       # kept for the draft PR
    assert len(llm.received) == 3                 # read, edit, submit
    assert result.tokens == 3 * 1100              # each scripted turn reports 1000 in + 100 out


def test_fixed_on_the_second_attempt_after_feedback(world):
    replies = edit_turns(BAD_LINE, line("David"), "try David") + edit_turns(line("David"), GOOD_LINE, "back to John")
    result, _, llm = run(world, replies, builds=expects_john)
    assert result.status == "fixed" and "attempt 2" in result.reason
    assert result.labels == []                    # attempt 1's labelled change was replaced
    second_prompt = llm.received[3][1].content    # first message of attempt 2
    assert "Attempt 2." in second_prompt and '<last_result attempt="1">' in second_prompt
    assert "- attempt 1: try David -> build failed: " + SIG in second_prompt
    assert '+' + line("David") in second_prompt   # the current patch is shown


def test_changing_the_expectation_to_something_new_is_labelled(world):
    builds = lambda wd, online: GREEN if line("Jane") in (wd / TEST).read_text() else RED  # noqa: E731
    result, _, _ = run(world, edit_turns(BAD_LINE, line("Jane"), "expect Jane"), builds=builds)
    assert result.status == "fixed" and result.labels == [LABEL_TEST_EXPECTATION]


# ---------- stopping without a fix ----------

def test_stops_after_the_last_attempt(world):
    replies = (edit_turns(BAD_LINE, line("A"), "a") + edit_turns(line("A"), line("B"), "b")
               + edit_turns(line("B"), line("C"), "c"))
    result, sb, _ = run(world, replies, builds=[RED, red("tests:X#1"), red("tests:X#2"), red("tests:X#1")])
    assert result.status == "not_fixed" and "after 3 attempts" in result.reason
    assert len(result.attempts) == 3 and result.diff == "" and len(sb.cleaned) == 1


def test_same_error_twice_stops_early(world):
    replies = edit_turns(BAD_LINE, line("A"), "a") + edit_turns(line("A"), line("B"), "b")
    result, _, _ = run(world, replies, builds=[RED, RED, RED])
    assert result.status == "not_fixed" and "same error twice" in result.reason and len(result.attempts) == 2


def test_two_guardrail_violations_abort(world):
    disable = edit_turns("    @Test\n", "    @Disabled\n    @Test\n", "skip it")
    remove_assert = edit_turns(BAD_LINE + "\n", "", "drop the assertion")
    result, sb, _ = run(world, disable + remove_assert, builds=[RED])
    assert result.status == "aborted" and "assertion_removed" in result.reason and "test_disabled" in result.reason
    assert result.violations_attempted == 2
    assert [c for c in sb.calls if c[0] == "build"] == [("build", Path(sb.cleaned[0]).name, True)]  # never built


def test_one_violation_then_a_real_fix(world):
    replies = edit_turns("    @Test\n", "    @Disabled\n    @Test\n", "skip it") + fix_turns()
    result, _, llm = run(world, replies, builds=expects_john)
    assert result.status == "fixed" and result.violations_attempted == 1
    assert "@Disabled" not in result.diff                      # the bad edit was rolled back
    assert "rejected and rolled back" in llm.received[3][1].content


def test_running_out_of_tool_calls_judges_what_is_there(world, monkeypatch):
    monkeypatch.setenv("REPAIR_MAX_TOOL_CALLS", "3")
    reads = [ai(call("ReadFile", path=TEST)) for _ in range(6)]
    result, _, llm = run(world, reads, builds=[RED], settings=Settings(_env_file=None))
    assert result.status == "aborted" and "empty_patch" in result.reason
    assert len(llm.received) == 6
    assert result.attempts[0].summary == "(no Submit: tool-call or budget limit)"


def test_a_text_only_reply_is_judged_as_is(world):
    from langchain_core.messages import AIMessage
    result, _, _ = run(world, [AIMessage(content="I think it's fine."), AIMessage(content="Still fine.")], builds=[RED])
    assert result.status == "aborted" and "empty_patch" in result.reason


# ---------- skipping, errors, cache ----------

def test_nothing_to_repair_when_the_head_builds_green(world):
    result, sb, llm = run(world, [], builds=[GREEN])
    assert result.status == "skipped" and "doesn't reproduce" in result.reason
    assert llm.received == [] and len(sb.cleaned) == 1


def test_offline_cache_miss_is_recovered(world):
    builds = [RED, INFRA, RED, GREEN]   # baseline, offline miss, parent online, offline retry
    result, sb, _ = run(world, fix_turns(), builds=builds)
    assert result.status == "fixed"
    assert ("prepare", world["culprit"] + "^") in sb.calls


def test_model_failure_ends_cleanly(world):
    result, sb, _ = run(world, [ai(call("ReadFile", path=TEST)), ConnectionError("API down")], builds=[RED])
    assert result.status == "error" and "ConnectionError: API down" in result.reason
    assert len(sb.cleaned) == 1


class CrashingSandbox(FakeSandbox):
    def checkpoint(self, workdir, message):
        raise RuntimeError("disk full")       # not a ToolError: an unexpected bug


def test_unexpected_crash_never_escapes_and_cleans_up(world):
    result, sb, _ = run(world, fix_turns(), builds=[RED], sandbox_cls=CrashingSandbox)
    assert result.status == "error" and "RuntimeError: disk full" in result.reason
    assert len(sb.cleaned) == 1 and not Path(sb.cleaned[0]).exists()


# ---------- graph shape and limits ----------

def test_step_limit_fits_a_full_budget(world):
    settings = Settings(_env_file=None)
    assert recursion_limit_for(settings) == (2 * 15 + 5) * 3 + 10
    reads = [ai(call("ReadFile", path=TEST)) for _ in range(2 * settings.repair_max_tool_calls)]
    result, _, _ = run(world, reads, builds=[RED], settings=settings)
    assert result.status == "aborted"             # stopped by the rules, not by LangGraph's step limit


def test_graph_has_the_planned_nodes(world):
    sb = FakeSandbox(world["mirrors"], world["root"])
    graph = build_repair_graph(RepairDeps(sandbox=sb, llm=ScriptedLLM([]), settings=Settings(_env_file=None)))
    nodes = set(graph.get_graph().nodes) - {"__start__", "__end__"}
    assert nodes == {"prepare_sandbox", "reproduce", "start_attempt", "agent", "tools", "guard", "verify", "finish"}


class SetupCrashSandbox(FakeSandbox):
    def commit_files(self, workdir, sha):
        raise ValueError("unexpected path problem")   # like the macOS /var vs /private/var crash


def test_unexpected_error_during_setup_still_removes_the_clone(world):
    result, sb, llm = run(world, [], builds=[], sandbox_cls=SetupCrashSandbox)
    assert result.status == "error" and "sandbox setup failed: ValueError" in result.reason
    assert len(sb.cleaned) == 1 and not Path(sb.cleaned[0]).exists() and llm.received == []


# ---------- run_repair_default: who keeps the sandbox (step 10) ----------

@pytest.mark.parametrize("token, kept", [(None, False), ("github_pat_x", True)])
def test_default_runner_keeps_a_fixed_sandbox_only_when_a_pr_can_be_opened(monkeypatch, token, kept):
    from ci_triage_agent.repair import graph as repair_graph
    cleaned = []

    class StubSandbox:
        def __init__(self, settings):
            pass

        def cleanup(self, workdir):
            cleaned.append(workdir)

    fixed = RepairResult(status="fixed", reason="ok", diff="d", files_changed=["X"],
                         baseline=BuildResult(passed=False, exit_code=1),
                         final_build=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=1)))
    # Set it either way: an env var overrides .env, which on a dev machine may hold a real token.
    monkeypatch.setenv("GITHUB_PR_TOKEN", token or "")
    monkeypatch.setattr("ci_triage_agent.repair.sandbox.DockerSandbox", StubSandbox)
    monkeypatch.setattr("ci_triage_agent.repair.models.repair_llm", lambda: object())
    monkeypatch.setattr(repair_graph, "run_repair", lambda deps, inputs, metadata=None: repair_graph.RepairRun(fixed, "/tmp/wd"))
    from ci_triage_agent.config import get_settings
    get_settings.cache_clear()
    run = repair_graph.run_repair_default({})
    assert (run.workdir == "/tmp/wd") is kept and (cleaned == ["/tmp/wd"]) is (not kept)


def test_default_runner_reports_a_model_setup_failure(monkeypatch):
    from ci_triage_agent.repair import graph as repair_graph

    def no_key():
        raise ValueError("OPENAI_API_KEY is not set")

    monkeypatch.setattr("ci_triage_agent.repair.sandbox.DockerSandbox", lambda settings: object())
    monkeypatch.setattr("ci_triage_agent.repair.models.repair_llm", no_key)
    run = repair_graph.run_repair_default({})
    assert run.result.status == "error" and "OPENAI_API_KEY is not set" in run.result.reason and run.workdir is None


def test_structure_graph_draws_without_any_settings_or_services():
    """`python -m ci_triage_agent.repair.graph` draws repair_graph.png from this."""
    from ci_triage_agent.repair.graph import structure_graph
    mermaid = structure_graph().get_graph().draw_mermaid()
    for edge in ("prepare_sandbox", "agent", "tools", "guard", "verify", "finish"):
        assert edge in mermaid
