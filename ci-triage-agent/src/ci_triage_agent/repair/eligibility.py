"""Should the Repair Agent run at all? And after reproducing: should it continue?

Two decision points, both plain code:

1. ``check_repair_eligible`` runs before the human approval step, so the
   reviewer is only offered "Attempt repair" when it makes sense:

   - the triage category can be fixed by a code change
   - a culprit commit was found (it defines which files may be edited)
   - triage was confident enough (build_22 flips between infra and test_failure)
   - no later build of the same branch has already passed

   The triage checks are a pure function (``assess_triage``). The Jenkins
   lookup is injected, so tests never call Jenkins.

2. ``judge_reproduction`` runs after the sandbox has built the branch head.
   It decides between proceed, "already fixed", "doesn't reproduce" and
   "different error". "Same error" compares error signatures: the one from
   the Jenkins log and the one from the sandbox build. They agree on all four
   eval cases (step 2 reference check).
"""

import logging
from dataclasses import asdict, dataclass
from typing import Any, Callable, Literal, Mapping, Optional

from ci_triage_agent.config import Settings, get_settings
from ci_triage_agent.errors import ToolError
from ci_triage_agent.repair.reports import error_signature, failing_tests_from_console
from ci_triage_agent.repair.schema import BuildResult
from ci_triage_agent.tools import jenkins_tool

logger = logging.getLogger(__name__)

# LogAnalysis.category values a code change can fix. The fine-grained classes
# (compile_error, spring_context, ...) exist only in the eval labels.
REPAIRABLE_CATEGORIES = frozenset({"code_bug", "test_failure", "dependency", "config"})

LaterGreenFinder = Callable[[str, int, Optional[str]], Optional[int]]


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reason: str
    later_green_build: Optional[int] = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def assess_triage(analysis: Optional[Mapping[str, Any]], correlation: Optional[Mapping[str, Any]],
                  min_confidence: float) -> Eligibility:
    """The triage-only checks. Pure: no I/O."""
    if not analysis:
        return Eligibility(False, "no failure analysis")
    category = analysis.get("category")
    if category not in REPAIRABLE_CATEGORIES:
        return Eligibility(False, f"category '{category}' isn't caused by a code change")
    if not (correlation or {}).get("culprit_sha"):
        return Eligibility(False, "no culprit commit identified, so there's no safe scope for an edit")
    confidence = float(analysis.get("confidence") or 0.0)
    if confidence < min_confidence:
        return Eligibility(False, f"triage confidence {confidence:.0%} is below {min_confidence:.0%}")
    return Eligibility(True, "eligible")


def check_repair_eligible(state: Mapping[str, Any], *, settings: Optional[Settings] = None,
                          find_later_green: Optional[LaterGreenFinder] = None) -> Eligibility:
    """Triage checks, then "has a later build of this branch already passed?".

    If Jenkins can't be asked, the repair stays eligible: the sandbox builds
    the branch head before any edit, which also catches an existing fix.
    Failing open here costs one sandbox build; failing closed would hide the
    option from the reviewer because of a network blip.
    """
    settings = settings or get_settings()
    if not settings.repair_enabled:
        return Eligibility(False, "repair is turned off (REPAIR_ENABLED=false)")
    triage = assess_triage(state.get("analysis"), state.get("correlation"), settings.repair_min_confidence)
    if not triage.eligible:
        return triage

    job, build = state.get("job_name"), state.get("build_number")
    if not job or build is None:
        return Eligibility(True, "eligible (no build number, so no check for a later green build)")
    find = find_later_green or jenkins_tool.later_green_build
    try:
        later = find(job, int(build), state.get("branch"))
    except ToolError as exc:
        logger.warning("Couldn't check for a later green build: %s", exc)
        return Eligibility(True, f"eligible (couldn't check for a later green build: {exc})")
    if later is not None:
        where = f"on {state['branch']}" if state.get("branch") else "of this job"
        return Eligibility(False, f"build #{later} {where} already passed", later_green_build=later)
    return Eligibility(True, "eligible")


# --------------------------------------------------------------------------
# After the sandbox built the branch head
# --------------------------------------------------------------------------
def jenkins_signature(log: str) -> str:
    """Error signature of the Jenkins console log, comparable with a sandbox build's."""
    return error_signature(log or "", failing_tests_from_console(log or ""))


@dataclass(frozen=True)
class ReproduceDecision:
    proceed: bool
    status: Optional[Literal["skipped", "error"]]   # None when proceeding
    reason: str


def judge_reproduction(*, built_sha: str, head_sha: str, head_build: BuildResult,
                       jenkins_sig: str) -> ReproduceDecision:
    """Decide what the clean build of the branch head means.

    ============  ==========================  ==========================================
    branch head   sandbox build of the head   decision
    ============  ==========================  ==========================================
    any           couldn't run (infra)        error
    unchanged     passes                      skipped: doesn't reproduce (flaky/env)
    moved         passes                      skipped: already fixed at the new head
    any           fails like Jenkins          proceed
    unchanged     fails differently           skipped: sandbox and Jenkins disagree
    moved         fails differently           skipped: new failure, needs its own triage
    ============  ==========================  ==========================================

    An unknown Jenkins signature can't be compared, so any failure counts as
    reproduced.
    """
    moved = not head_sha.startswith(built_sha[:7]) and not built_sha.startswith(head_sha[:7])
    at = f"branch head {head_sha[:7]}" if moved else f"{built_sha[:7]}"
    if head_build.infra_error:
        first = head_build.error_excerpt.splitlines()[0] if head_build.error_excerpt else head_build.error_signature
        return ReproduceDecision(False, "error", f"couldn't build {at} in the sandbox: {first}")
    if head_build.passed:
        if moved:
            return ReproduceDecision(False, "skipped", f"already fixed: {at} builds green")
        return ReproduceDecision(False, "skipped", f"doesn't reproduce: {at} builds green in the sandbox "
                                                   "(likely flaky or environment-specific)")
    got = head_build.error_signature
    if jenkins_sig in ("", "unknown") or got == jenkins_sig:
        return ReproduceDecision(True, None, f"reproduced at {at}: {got}")
    if moved:
        return ReproduceDecision(False, "skipped", f"{at} fails with a different error ({got}, "
                                                   f"Jenkins had {jenkins_sig}); it needs its own triage")
    return ReproduceDecision(False, "skipped", f"the sandbox fails differently from Jenkins "
                                               f"(sandbox {got}, Jenkins {jenkins_sig})")
