"""Pure decisions for the repair loop: no I/O, no LLM, no LangGraph.

Keeping these out of the nodes means every rule that decides *when to stop*
and *what the result says* lives in one place and is tested on plain dicts:

- ``allowed_paths_for``: which files the agent may edit
- ``budget_problem``: tokens, cost or time used up?
- ``outcome``: after each guard or verify step, stop (and with which status
  and reason) or start another attempt. The routers and the finish node both
  call it, so "why did it stop?" can't disagree between them.
"""

from pathlib import PurePosixPath
from typing import Any, Iterable, Mapping, Optional

from ci_triage_agent.config import Settings
from ci_triage_agent.repair.guardrails import counts_ok, is_blocked, is_test_file
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairStatus

_TEST_SUFFIXES = ("Test", "Tests", "IT")


# --------------------------------------------------------------------------
# Scope
# --------------------------------------------------------------------------
def allowed_paths_for(culprit_files: Iterable[str], repo_files: Iterable[str]) -> list[str]:
    """Files the culprit commit touched, plus the tests of the main classes it touched.

    ``StudentController.java`` -> ``StudentControllerTest.java``,
    ``StudentControllerTests.java`` or ``StudentControllerIT.java`` wherever
    they are in the repo. Blocked files are never included. Files the culprit
    deleted aren't in the repo any more and drop out.
    """
    repo = {p for p in repo_files if not is_blocked(p)}
    allowed = {p for p in culprit_files if p in repo}
    stems = {PurePosixPath(p).stem for p in allowed if p.endswith(".java") and not is_test_file(p)}
    wanted = {f"{stem}{suffix}.java" for stem in stems for suffix in _TEST_SUFFIXES}
    allowed |= {p for p in repo if is_test_file(p) and PurePosixPath(p).name in wanted}
    return sorted(allowed)


# --------------------------------------------------------------------------
# Budget
# --------------------------------------------------------------------------
def token_cost(usage: Optional[Mapping[str, Any]], settings: Settings) -> tuple[int, float]:
    """(tokens, USD) for one model call, from LangChain's ``usage_metadata``.

    Priced with REPAIR_MODEL's own price (``Settings.repair_price``); 0 USD when
    the model has no known price.
    """
    usage = usage or {}
    tokens_in = int(usage.get("input_tokens") or 0)
    tokens_out = int(usage.get("output_tokens") or 0)
    price = settings.repair_price
    if price is None:
        return tokens_in + tokens_out, 0.0
    usd = (tokens_in * price.input_usd_per_mtok + tokens_out * price.output_usd_per_mtok) / 1e6
    return tokens_in + tokens_out, usd


def budget_problem(state: Mapping[str, Any], settings: Settings, now: float) -> Optional[str]:
    """Why the run is out of budget, or None. Cost only counts when prices are configured."""
    tokens = int(state.get("tokens") or 0)
    if tokens >= settings.repair_max_tokens:
        return f"token budget used up ({tokens:,} of {settings.repair_max_tokens:,})"
    cost = float(state.get("cost_usd") or 0.0)
    if cost >= settings.repair_cost_cap_usd:
        return f"cost cap reached (${cost:.2f} of ${settings.repair_cost_cap_usd:.2f})"
    started = state.get("started_at")
    elapsed = now - float(started) if started is not None else 0.0
    if elapsed >= settings.repair_wall_clock_s:
        return f"time limit reached ({elapsed:.0f}s of {settings.repair_wall_clock_s}s)"
    return None


# --------------------------------------------------------------------------
# When to stop
# --------------------------------------------------------------------------
def attempts_of(state: Mapping[str, Any]) -> list[Attempt]:
    return [Attempt.model_validate(a) for a in state.get("attempts") or []]


def baseline_of(state: Mapping[str, Any]) -> Optional[BuildResult]:
    raw = state.get("baseline")
    return BuildResult.model_validate(raw) if raw else None


def is_verified_fix(state: Mapping[str, Any], attempt: Attempt) -> tuple[bool, str]:
    """Green build *and* no tests lost or newly skipped compared with the baseline."""
    build, baseline = attempt.build, baseline_of(state)
    if build is None or not build.passed:
        return False, "build failed"
    if baseline is None:
        return False, "no baseline to compare test counts with"
    return counts_ok(baseline.counts, build.counts)


def outcome(state: Mapping[str, Any], settings: Settings, now: float) -> Optional[tuple[RepairStatus, str]]:
    """Stop (status, reason) or continue (None). Called after every guard and verify step.

    Order matters: a verified fix wins over everything; a second guardrail
    violation aborts; then the limits on attempts, progress and budget.
    """
    if state.get("repair_result"):
        decided = state["repair_result"]
        return decided["status"], decided["reason"]
    attempts = attempts_of(state)
    if not attempts:
        return None
    last = attempts[-1]

    if last.build is not None:
        ok, why = is_verified_fix(state, last)
        if ok:
            return "fixed", f"verified in the sandbox on attempt {last.number}: {why}"
        if last.build.infra_error:
            return "error", f"the offline build couldn't run: {last.build.error_excerpt or last.build.error_signature}"

    rejected = [a for a in attempts if a.violations]
    if len(rejected) >= 2:
        rules = sorted({v.rule for a in rejected for v in a.violations})
        return "aborted", f"patches broke the guardrails twice ({', '.join(rules)})"

    if last.number >= settings.repair_max_attempts:
        return "not_fixed", f"no verified fix after {last.number} attempts; last result: {describe(last)}"

    built = [a for a in attempts if a.build is not None and not a.build.passed]
    if len(built) >= 2 and built[-1].build.error_signature == built[-2].build.error_signature \
            and built[-1] is last:
        return "not_fixed", f"same error twice in a row ({last.build.error_signature}); no progress"

    problem = budget_problem(state, settings, now)
    if problem:
        return "not_fixed", problem
    return None


def describe(attempt: Attempt) -> str:
    """One line about how an attempt ended, for reasons and for the next prompt."""
    if attempt.violations:
        return "rejected by the guardrails: " + "; ".join(v.detail for v in attempt.violations)
    if attempt.build is None:
        return "not built"
    if attempt.build.passed:
        return "build passed"
    return f"build failed: {attempt.build.error_signature}"
