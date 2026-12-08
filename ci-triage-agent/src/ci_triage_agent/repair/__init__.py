"""Repair Agent: tries to prove a minimal patch for a triaged build failure.

The rest of the system is a fixed workflow. This package is the one bounded
agent loop: the LLM explores and edits a sandboxed clone, while code reproduces
the failure, checks the patch against guardrails, builds it offline and decides
when to stop. Its output is a ``RepairResult`` and, if the patch is proven, a
draft pull request that a human reviews.

Naming: "fix" already means the RCA's proposed fix (``propose_fix``,
``state["fix"]``, ``FixProposal``). "Repair" is the attempt to prove a patch.
"""

from ci_triage_agent.repair.schema import (
    TOOL_ARG_MODELS,
    Attempt,
    BuildResult,
    EditFile,
    ListFiles,
    ReadFile,
    RepairResult,
    RepairStatus,
    SearchRepo,
    Submit,
    TestCounts,
    Violation,
    ViolationRule,
)
from ci_triage_agent.repair.state import RepairState

__all__ = [
    "TOOL_ARG_MODELS",
    "Attempt",
    "BuildResult",
    "EditFile",
    "ListFiles",
    "ReadFile",
    "RepairResult",
    "RepairState",
    "RepairStatus",
    "SearchRepo",
    "Submit",
    "TestCounts",
    "Violation",
    "ViolationRule",
]
