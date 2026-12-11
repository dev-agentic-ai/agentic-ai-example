"""Every entry point must import on its own, in a fresh interpreter.

In-process tests can hide circular imports: once one test module has imported
the triage graph, the cycle is already resolved for every later test. A fresh
process per module reproduces what `python -m ...` does.
"""

import subprocess
import sys

import pytest

ENTRY_POINTS = [
    "ci_triage_agent.main",
    "ci_triage_agent.agent",
    "ci_triage_agent.agent.graph",
    "ci_triage_agent.repair",
    "ci_triage_agent.repair.graph",
    "ci_triage_agent.repair.sandbox",
    "ci_triage_agent.repair.pr",
    "ci_triage_agent.evals.repair_eval",
    "ci_triage_agent.evals.repair_run",
    "ci_triage_agent.evals.repair_reference",
    "ci_triage_agent.evals.repair_harness",
    "ci_triage_agent.evals.run",
]


@pytest.mark.parametrize("module", ENTRY_POINTS)
def test_module_imports_in_a_fresh_interpreter(module):
    proc = subprocess.run([sys.executable, "-c", f"import {module}"], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]


def test_public_names_still_work():
    proc = subprocess.run([sys.executable, "-c",
                           "from ci_triage_agent.agent import graph, build_graph, TriageState; "
                           "assert callable(build_graph) and graph is not None and TriageState"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]


def test_unknown_name_is_an_attribute_error():
    import ci_triage_agent.agent as agent
    with pytest.raises(AttributeError):
        agent.nope  # noqa: B018
