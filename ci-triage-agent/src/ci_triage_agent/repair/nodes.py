"""Nodes and routers of the repair subgraph.

``RepairNodes`` gets everything it touches through ``RepairDeps`` (sandbox,
LLM, settings, clock), the way a Spring bean gets its collaborators through
its constructor. Tests pass fakes; nothing is monkeypatched.

Flow (wired in ``graph.py``)::

    prepare_sandbox -> reproduce -> start_attempt -> agent <-> tools
                                          ^             |
                                          |           guard --(clean)--> verify
                                          |             |                  |
                                          +--(continue)-+------------------+
                                                        |
                                                      finish

What each node owns:

- prepare_sandbox  clone the branch head; culprit diff and files from git; allowed files
- reproduce        online build of the clean head + cache warm-up; judge the result
- start_attempt    fresh, compact context for the model
- agent / tools    the only LLM part: read, search, edit, submit
- guard            whole-patch rules; checkpoint (commit) or rollback
- verify           offline build; pom prefetch; one cache fallback
- finish           RepairResult; clean up the sandbox unless the fix goes to a PR

Every stop decision comes from ``policy.outcome``. Integration errors
(git, Docker, the model API) end the run with status "error" instead of
crashing the parent graph: the RCA email must still go out.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from ci_triage_agent.config import Settings
from ci_triage_agent.errors import ToolError
from ci_triage_agent.repair.eligibility import judge_reproduction
from ci_triage_agent.repair.guardrails import GuardContext, check_diff, culprit_relations
from ci_triage_agent.repair.policy import (
    allowed_paths_for,
    attempts_of,
    baseline_of,
    budget_problem,
    outcome,
    token_cost,
)
from ci_triage_agent.repair.prompts import REPAIR_SYSTEM, attempt_message
from ci_triage_agent.repair.sandbox import Sandbox
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, RepairStatus
from ci_triage_agent.repair.workspace import Workspace, call_tool

logger = logging.getLogger(__name__)

SUBMIT = "Submit"
SUBMIT_ACK = "Submitted. Code will now check and build your patch."


class RepairLLM(Protocol):
    """A chat model with the repair tools bound (``bind_tools``)."""

    def invoke(self, messages: list[BaseMessage]) -> AIMessage: ...


@dataclass
class RepairDeps:
    sandbox: Sandbox
    llm: RepairLLM
    settings: Settings
    clock: Callable[[], float] = field(default=time.monotonic)


def _result(status: RepairStatus, reason: str, **extra: Any) -> dict:
    return {"repair_result": RepairResult(status=status, reason=reason, **extra).model_dump()}


class RepairNodes:
    def __init__(self, deps: RepairDeps):
        self.sandbox = deps.sandbox
        self.llm = deps.llm
        self.settings = deps.settings
        self.clock = deps.clock

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------
    def prepare_sandbox(self, state: Mapping[str, Any]) -> dict:
        update: dict[str, Any] = {"started_at": self.clock(), "attempt": 0, "attempts": [], "labels": [],
                                  "tokens": 0, "cost_usd": 0.0, "warmed_from_parent": False}
        culprit_sha = (state.get("culprit") or {}).get("sha")
        ref = state.get("branch") or state.get("commit_sha")
        if not state.get("repo_name") or not culprit_sha or not ref:
            return {**update, **_result("error", "missing input: repository, culprit commit or branch")}
        try:
            workdir = self.sandbox.prepare(state["repo_name"], ref)
        except ToolError as exc:
            return {**update, **_result("error", f"couldn't prepare the sandbox: {exc}")}
        update["workdir"] = workdir   # from here on, finish (or run_repair's crash handler) cleans it up
        try:
            culprit_files = self.sandbox.commit_files(workdir, culprit_sha)
            update["head_sha"] = self.sandbox.head(workdir)
            update["culprit_diff"] = self.sandbox.commit_diff(workdir, culprit_sha)
            repo_files = [rel for _, rel in Workspace(workdir, []).iter_files()]
        except ToolError as exc:
            return {**update, **_result("error", f"couldn't read the culprit commit {culprit_sha[:7]}: {exc}")}
        except Exception as exc:  # unexpected: the clone exists but isn't in state yet, so clean it up here
            logger.exception("Sandbox setup failed")
            return {**update, **_result("error", f"sandbox setup failed: {type(exc).__name__}: {exc}")}
        update["allowed_paths"] = allowed_paths_for(culprit_files, repo_files)
        if not update["allowed_paths"]:
            return {**update, **_result("skipped", "none of the culprit's files can be edited "
                                                   "(deleted since, or blocked: CI config, secrets)")}
        logger.info("Repair sandbox ready at %s; allowed files: %s", update["head_sha"][:7], update["allowed_paths"])
        return update

    def reproduce(self, state: Mapping[str, Any]) -> dict:
        workdir = state["workdir"]
        baseline = self.sandbox.run_build(workdir, online=True)  # human-written code only
        warm = self.sandbox.prefetch(workdir)                    # later-phase plugins, still unpatched
        if not warm.passed:
            logger.info("Cache warm-up didn't finish (%s); continuing", warm.error_signature)
        decision = judge_reproduction(built_sha=state.get("commit_sha") or state["head_sha"],
                                      head_sha=state["head_sha"], head_build=baseline,
                                      jenkins_sig=state.get("jenkins_signature") or "")
        if not baseline.passed and baseline.error_signature in ("unknown", "infra"):
            # Otherwise the log only says "unknown": say why, so a skip can be explained later.
            excerpt = " | ".join(baseline.error_excerpt.splitlines()[:5]) or "(no output)"
            logger.warning("Baseline build failed without a recognisable error (exit %s, %.1f s): %s",
                           baseline.exit_code, baseline.seconds, excerpt)
        logger.info("Reproduce: %s", decision.reason)
        update: dict[str, Any] = {"baseline": baseline.model_dump()}
        if not decision.proceed:
            update.update(_result(decision.status, decision.reason, baseline=baseline))
        return update

    # ------------------------------------------------------------------
    # Agent loop
    # ------------------------------------------------------------------
    def start_attempt(self, state: Mapping[str, Any]) -> dict:
        attempt = int(state.get("attempt") or 0) + 1
        current = self.sandbox.diff(state["workdir"], state["head_sha"])
        return {
            "attempt": attempt,
            "tool_calls": 0,
            "files_read": [],
            "pending_summary": None,
            "messages": [SystemMessage(REPAIR_SYSTEM), HumanMessage(attempt_message(state, attempt, current))],
        }

    def agent(self, state: Mapping[str, Any]) -> dict:
        try:
            ai = self.llm.invoke(state["messages"])
        except Exception as exc:  # the provider failed after its own retries: end cleanly
            logger.exception("Repair model call failed")
            return _result("error", f"model call failed: {type(exc).__name__}: {exc}")
        tokens, usd = token_cost(getattr(ai, "usage_metadata", None), self.settings)
        submit = next((c for c in ai.tool_calls if c["name"] == SUBMIT), None)
        return {
            "messages": [*state["messages"], ai],
            "tokens": int(state.get("tokens") or 0) + tokens,
            "cost_usd": float(state.get("cost_usd") or 0.0) + usd,
            "pending_summary": str((submit["args"] or {}).get("summary", "")) if submit else None,
        }

    def tools(self, state: Mapping[str, Any]) -> dict:
        ws = Workspace(state["workdir"], state.get("allowed_paths") or [])
        files_read = set(state.get("files_read") or [])
        ai: AIMessage = state["messages"][-1]
        replies, used = [], 0
        for call in ai.tool_calls:
            if call["name"] == SUBMIT:
                content = SUBMIT_ACK
            else:
                content = call_tool(ws, call["name"], call.get("args"), files_read)
                used += 1
            replies.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))
        return {"messages": [*state["messages"], *replies],
                "files_read": sorted(files_read),
                "tool_calls": int(state.get("tool_calls") or 0) + used}

    # ------------------------------------------------------------------
    # Judge the patch
    # ------------------------------------------------------------------
    def guard(self, state: Mapping[str, Any]) -> dict:
        workdir, head = state["workdir"], state["head_sha"]
        try:
            diff = self.sandbox.diff(workdir, head)
            ctx = GuardContext(allowed_paths=frozenset(state.get("allowed_paths") or []),
                               culprit_diff=state.get("culprit_diff") or "",
                               max_diff_lines=self.settings.repair_max_diff_lines,
                               max_files=self.settings.repair_max_files)
            checked = check_diff(diff, ctx)
            summary = state.get("pending_summary")
            attempt = Attempt(number=int(state["attempt"]), diff=diff, tool_calls=int(state.get("tool_calls") or 0),
                              summary=summary if summary is not None else "(no Submit: tool-call or budget limit)",
                              violations=checked.violations)
            update: dict[str, Any] = {"attempts": [*(state.get("attempts") or []), attempt.model_dump()]}
            if checked.violations:
                logger.info("Guard rejected attempt %s: %s", attempt.number, [v.rule for v in checked.violations])
                self.sandbox.rollback(workdir, state.get("last_checkpoint") or head)  # labels stay as they were
            else:
                update["last_checkpoint"] = self.sandbox.checkpoint(workdir, f"repair attempt {attempt.number}")
                # The diff is the whole patch against the head, so this check replaces earlier ones:
                # a labelled change in attempt 1 that attempt 2 reverts leaves no label.
                update["labels"] = checked.labels
            return update
        except ToolError as exc:
            return _result("error", f"couldn't check the patch: {exc}")

    def verify(self, state: Mapping[str, Any]) -> dict:
        workdir = state["workdir"]
        update: dict[str, Any] = {}
        try:
            changed = self.sandbox.changed_files(workdir, state["head_sha"])
        except ToolError as exc:
            return _result("error", f"couldn't read the patch: {exc}")
        build: Optional[BuildResult] = None
        if any(p == "pom.xml" or p.endswith("/pom.xml") for p in changed):
            pre = self.sandbox.prefetch(workdir)  # download only; no project code runs
            if not pre.passed and not pre.infra_error:
                build = pre                        # e.g. the new dependency version doesn't exist
        if build is None:
            build = self.sandbox.run_build(workdir, online=False)
            if build.infra_error and not state.get("warmed_from_parent"):
                self._warm_from_parent(state)
                update["warmed_from_parent"] = True
                build = self.sandbox.run_build(workdir, online=False)
        attempts = list(state.get("attempts") or [])
        last = Attempt.model_validate(attempts[-1])
        attempts[-1] = last.model_copy(update={"build": build}).model_dump()
        logger.info("Verify attempt %s: %s", last.number, "passed" if build.passed else build.error_signature)
        return {**update, "attempts": attempts}

    def _warm_from_parent(self, state: Mapping[str, Any]) -> None:
        """Offline cache miss: build the culprit's parent online once to fill the Maven cache.

        The parent is human-written code from before the bug, so it usually
        compiles and runs the tests, which downloads the test plugins too.
        Patched code is never built online.
        """
        ref = f"{state['culprit']['sha']}^"
        logger.info("Offline cache miss; warming the cache with an online build of %s", ref)
        try:
            other = self.sandbox.prepare(state["repo_name"], ref)
        except ToolError as exc:
            logger.warning("Cache warm-up from the culprit's parent failed: %s", exc)
            return
        try:
            self.sandbox.run_build(other, online=True)
        finally:
            self.sandbox.cleanup(other)

    # ------------------------------------------------------------------
    # Result
    # ------------------------------------------------------------------
    def finish(self, state: Mapping[str, Any]) -> dict:
        now = self.clock()
        decided = outcome(state, self.settings, now) or ("not_fixed", "stopped")
        status, reason = decided
        attempts = attempts_of(state)
        workdir, head = state.get("workdir"), state.get("head_sha")
        diff, files, relations = "", [], []
        if status == "fixed" and workdir and head:
            diff = self.sandbox.diff(workdir, head)
            files = self.sandbox.changed_files(workdir, head)
            relations = culprit_relations(diff, state.get("culprit_diff") or "")
        result = RepairResult(
            status=status,
            reason=reason,
            diff=diff,
            files_changed=files,
            allowed_paths=list(state.get("allowed_paths") or []),
            base_sha=head,
            culprit_relations=relations,
            baseline=baseline_of(state),
            final_build=next((a.build for a in reversed(attempts) if a.build is not None), None),
            attempts=attempts,
            labels=list(state.get("labels") or []),
            reasoning=attempts[-1].summary if attempts else "",
            violations_attempted=sum(1 for a in attempts if a.violations),
            tokens=int(state.get("tokens") or 0),
            cost_usd=round(float(state.get("cost_usd") or 0.0), 6),
            seconds=round(max(0.0, now - float(state["started_at"])), 2) if state.get("started_at") is not None else 0.0,
        )
        if workdir and status != "fixed":
            self.sandbox.cleanup(workdir)  # a fixed sandbox is kept for the draft PR, which cleans up
        logger.info("Repair finished: %s (%s)", status, reason)
        return {"repair_result": result.model_dump(), "messages": []}

    # ------------------------------------------------------------------
    # Routers (pure: read state, return the next node's name)
    # ------------------------------------------------------------------
    @staticmethod
    def route_after_setup(state: Mapping[str, Any]) -> str:
        return "finish" if state.get("repair_result") else "next"

    def route_after_agent(self, state: Mapping[str, Any]) -> str:
        if state.get("repair_result"):
            return "finish"
        return "tools" if state["messages"][-1].tool_calls else "guard"

    def route_after_tools(self, state: Mapping[str, Any]) -> str:
        if state.get("pending_summary") is not None:
            return "guard"
        if int(state.get("tool_calls") or 0) >= self.settings.repair_max_tool_calls:
            return "guard"                 # out of tool calls: judge whatever is there
        if budget_problem(state, self.settings, self.clock()):
            return "guard"
        return "agent"

    def route_after_guard(self, state: Mapping[str, Any]) -> str:
        if state.get("repair_result"):
            return "finish"
        last = attempts_of(state)[-1]
        if not last.violations:
            return "verify"
        return "finish" if outcome(state, self.settings, self.clock()) else "start_attempt"

    def route_after_verify(self, state: Mapping[str, Any]) -> str:
        return "finish" if outcome(state, self.settings, self.clock()) else "start_attempt"
