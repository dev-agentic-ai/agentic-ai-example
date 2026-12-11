"""The repair subgraph: wiring of ``RepairNodes``, plus a safe way to run it.

    START -> prepare_sandbox -> reproduce -> start_attempt -> agent <-> tools
                  |               |              ^              |
                  +---------------+--> finish    |            guard -> verify
                                         ^       +-- continue --+--------+
                                         +---------- stop ------+--------+

Two entry points:

- ``build_repair_graph(deps)``: the compiled graph (also handy for LangGraph
  Studio and for drawing the diagram).
- ``run_repair(deps, inputs)``: what the main graph calls. It sets a step
  limit that fits the configured budget, and it never raises: an unexpected
  crash becomes an "error" RepairResult and the sandbox is cleaned up, so
  the RCA email still goes out.

Ownership of the sandbox: when the result is "fixed", the clone is kept and
``RepairRun.workdir`` points to it; the caller (draft PR step, or a CLI)
must call ``sandbox.cleanup(workdir)`` when done. Every other outcome has
already been cleaned up and ``workdir`` is None.
"""

import logging
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph

from ci_triage_agent.config import Settings
from ci_triage_agent.repair.nodes import RepairDeps, RepairNodes
from ci_triage_agent.repair.schema import RepairResult
from ci_triage_agent.repair.state import RepairState

logger = logging.getLogger(__name__)


def build_repair_graph(deps: RepairDeps):
    n = RepairNodes(deps)
    g = StateGraph(RepairState)

    g.add_node("prepare_sandbox", n.prepare_sandbox)
    g.add_node("reproduce", n.reproduce)
    g.add_node("start_attempt", n.start_attempt)
    g.add_node("agent", n.agent)
    g.add_node("tools", n.tools)
    g.add_node("guard", n.guard)
    g.add_node("verify", n.verify)
    g.add_node("finish", n.finish)

    g.add_edge(START, "prepare_sandbox")
    g.add_conditional_edges("prepare_sandbox", n.route_after_setup, {"next": "reproduce", "finish": "finish"})
    g.add_conditional_edges("reproduce", n.route_after_setup, {"next": "start_attempt", "finish": "finish"})
    g.add_edge("start_attempt", "agent")
    g.add_conditional_edges("agent", n.route_after_agent, {"tools": "tools", "guard": "guard", "finish": "finish"})
    g.add_conditional_edges("tools", n.route_after_tools, {"agent": "agent", "guard": "guard"})
    g.add_conditional_edges("guard", n.route_after_guard,
                            {"verify": "verify", "start_attempt": "start_attempt", "finish": "finish"})
    g.add_conditional_edges("verify", n.route_after_verify, {"start_attempt": "start_attempt", "finish": "finish"})
    g.add_edge("finish", END)
    return g.compile()


def recursion_limit_for(settings: Settings) -> int:
    """LangGraph step limit that fits the budget (LangGraph's default of 25 is far too low).

    Per attempt: start_attempt + (agent + tools) per tool-calling turn + a final
    agent turn + guard + verify. Setup and finish add a few more. The budget
    stops the loop long before this; the limit only catches a wiring bug.
    """
    per_attempt = 2 * settings.repair_max_tool_calls + 5
    return per_attempt * settings.repair_max_attempts + 10


@dataclass(frozen=True)
class RepairRun:
    result: RepairResult
    workdir: Optional[str] = None   # set only when fixed: the caller owns cleanup


def run_repair(deps: RepairDeps, inputs: Mapping[str, Any], *,
               metadata: Optional[Mapping[str, Any]] = None) -> RepairRun:
    """Run the subgraph to the end. Never raises; always returns a RepairRun.

    ``metadata`` goes to LangSmith with the trace (e.g. job, build, case id).
    """
    graph = build_repair_graph(deps)
    config = {"recursion_limit": recursion_limit_for(deps.settings), "run_name": "repair_agent",
              "tags": ["repair"], "metadata": {"repair_model": deps.settings.repair_model, **(metadata or {})}}
    last: dict[str, Any] = dict(inputs)
    try:
        for state in graph.stream(dict(inputs), config, stream_mode="values"):
            last = state
    except GraphRecursionError:
        logger.exception("Repair graph hit its step limit")
        return RepairRun(_crashed(deps, last, "the repair loop hit its step limit"))
    except Exception as exc:  # a bug or an unexpected library error: never take the parent graph down
        logger.exception("Repair graph crashed")
        return RepairRun(_crashed(deps, last, f"repair crashed: {type(exc).__name__}: {exc}"))
    result = RepairResult.model_validate(last["repair_result"])
    return RepairRun(result, last.get("workdir") if result.status == "fixed" else None)


def run_repair_default(inputs: Mapping[str, Any], *, metadata: Optional[Mapping[str, Any]] = None) -> RepairRun:
    """Run a repair with the real dependencies: Docker sandbox, REPAIR_MODEL, settings.

    What the triage graph's ``attempt_repair`` node calls. A fixed sandbox is
    kept (``RepairRun.workdir``) only when a draft PR can be opened
    (GITHUB_PR_TOKEN set); the PR node then removes it. Otherwise it's removed
    here: the verified diff is in the result either way. Never raises.
    """
    from ci_triage_agent.config import get_settings
    from ci_triage_agent.repair.models import repair_llm
    from ci_triage_agent.repair.sandbox import DockerSandbox

    settings = get_settings()
    if not settings.repair_cost_tracked:
        logger.warning("No price for REPAIR_MODEL=%s: cost isn't tracked and REPAIR_COST_CAP_USD won't stop "
                       "a run (token and time limits still apply). Add it to DEFAULT_MODEL_PRICES in config.py "
                       "or to REPAIR_MODEL_PRICES in .env", settings.repair_model)
    sandbox = DockerSandbox(settings)
    try:
        deps = RepairDeps(sandbox=sandbox, llm=repair_llm(), settings=settings)
    except Exception as exc:  # e.g. missing API key for REPAIR_MODEL
        logger.exception("Couldn't set up the repair model")
        return RepairRun(RepairResult(status="error",
                                      reason=f"couldn't set up the repair model: {type(exc).__name__}: {exc}"))
    run = run_repair(deps, inputs, metadata=metadata)
    if run.workdir and not settings.github_pr_token:
        sandbox.cleanup(run.workdir)
        return RepairRun(run.result)
    return run


def _crashed(deps: RepairDeps, last: Mapping[str, Any], reason: str) -> RepairResult:
    workdir = last.get("workdir")
    if workdir:
        try:
            deps.sandbox.cleanup(workdir)
        except Exception:
            logger.exception("Couldn't clean up the repair sandbox at %s", workdir)
    return RepairResult(status="error", reason=reason,
                        attempts=last.get("attempts") or [],
                        baseline=last.get("baseline"))


def structure_graph():
    """The repair graph for drawing only: no sandbox, model or settings is touched."""
    return build_repair_graph(RepairDeps(sandbox=None, llm=None, settings=None))


def export_graph_png(path: str = "repair_graph.png") -> None:
    """Render the repair graph to a PNG. Needs network access (mermaid.ink), like graph.png."""
    structure_graph().get_graph().draw_mermaid_png(output_file_path=path)


if __name__ == "__main__":
    print(structure_graph().get_graph().draw_mermaid())
    export_graph_png()
