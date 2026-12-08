"""Turn Maven output into facts the Repair Agent can act on.

- ``parse_surefire``: exact test counts and failing tests from the XML reports.
  The "test count must not drop" guardrail depends on these numbers, which is
  why they come from XML and not from the console.
- ``failing_tests_from_console``: fallback when no XML was written.
- ``error_signature``: a short, stable key for "is this the same error as
  last time?" (no line numbers, paths or timings), used to stop a loop that
  makes no progress and to check that a moved branch still fails the same way.
- ``error_excerpt``: the part of the output worth showing the LLM.
"""

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ci_triage_agent.repair.schema import TestCounts

logger = logging.getLogger(__name__)

MAX_EXCERPT_LINES = 40
MAX_EXCERPT_CHARS = 4000
MAX_LINE_CHARS = 300

# Absolute workspace prefixes that only add noise: the sandbox copy (/work/) and any CI
# workspace like /var/jenkins_home/workspace/<job>/ or /home/jenkins/agent/workspace/<job>/.
# Only absolute paths after whitespace match, so a repo folder named "workspace" is kept.
_WORKSPACE = re.compile(r"(?:(?<!\S)/work/|(?<!\S)/\S*?/workspace/[^/\s]+/)")

# "[ERROR]   FooTest.bar:12 expected...", also with helper frames when the failure is
# inside a method the test calls: "FooTest.bar:43->names:38 » IllegalArgument -2".
_CONSOLE_TEST = re.compile(r"^\[ERROR\]\s{2,}(?:Run \d+: )?([\w$.]+)\.([\w$]+)(?::\d+)?(?:->[\w$.]+(?::\d+)?)*(?:\s|$)")
_COMPILE = re.compile(r"^\[ERROR\] \S*?([\w$]+\.java):\[\d+,\d+\] (.+)$")
_COORDS = r"([\w.\-]+(?::[\w.\-]+){2,})"   # group:artifact[:type]:version
# Maven words a missing artifact differently depending on version and on whether the
# failure is cached locally. Tried in order; all name the same artifact.
_MISSING_ARTIFACT = (
    re.compile(r"^\[ERROR\]\s+dependency: " + _COORDS + r" \(", re.M),         # Maven 3.9+ summary line
    re.compile(r"Could not (?:find|resolve) artifact " + _COORDS),              # first failure
    re.compile(_COORDS + r" was not found in "),                                # cached failure
    re.compile(r"Failure to find " + _COORDS),                                  # older cached failure
    re.compile(r"following artifacts could not be resolved: " + _COORDS),
)
_UNRESOLVED_DEPS = re.compile(r"Could not resolve dependencies for project ([\w.\-:]+)")
_FAILED_GOAL = re.compile(r"Failed to execute goal ([\w.\-]+):([\w.\-]+):[\w.\-]+:([\w\-]+)")

# [ERROR] lines Maven prints on every failure; they carry no information.
_BOILERPLATE = re.compile(
    r"^\[ERROR\]\s*(?:$|-> \[Help|To see the full stack trace|Re-run Maven|For more information"
    r"|\[Help \d|See dump files|See .*surefire-reports|BUILD FAILURE)"
)


def parse_surefire(report_dir: Path) -> tuple[TestCounts, list[str]]:
    """Sum surefire ``TEST-*.xml`` files. Failing tests are ``FQCN#method``.

    A test that failed and then passed on rerun (``<flakyFailure>``) is not
    failing. Unreadable files are skipped with a warning, not fatal.
    """
    counts = TestCounts()
    failing: list[str] = []
    for xml_file in sorted(Path(report_dir).glob("TEST-*.xml")):
        try:
            suite = ET.parse(xml_file).getroot()
        except ET.ParseError as exc:
            logger.warning("Skipping unreadable surefire report %s: %s", xml_file.name, exc)
            continue
        counts.run += int(suite.get("tests", 0))
        counts.failures += int(suite.get("failures", 0))
        counts.errors += int(suite.get("errors", 0))
        counts.skipped += int(suite.get("skipped", 0))
        for case in suite.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                failing.append(f"{case.get('classname')}#{case.get('name')}")
    return counts, failing


def failing_tests_from_console(output: str) -> list[str]:
    """``Class#method`` from Maven's ``Failures:`` / ``Errors:`` summary."""
    found: list[str] = []
    in_summary = False
    for line in output.splitlines():
        if re.match(r"^\[ERROR\] (Failures|Errors):\s*$", line):
            in_summary = True
            continue
        if in_summary:
            m = _CONSOLE_TEST.match(line)
            if m:
                found.append(f"{m.group(1)}#{m.group(2)}")
            elif not line.startswith("[ERROR]   "):
                in_summary = False
    return list(dict.fromkeys(found))


def _simple(test: str) -> str:
    """'com.acme.FooTest#bar' -> 'FooTest#bar', so XML and console names compare equal."""
    cls, _, method = test.partition("#")
    return f"{cls.rsplit('.', 1)[-1]}#{method}"


def error_signature(output: str, failing_tests: list[str]) -> str:
    """Stable key for the build's main error. Same failure -> same key."""
    if failing_tests:
        return "tests:" + ",".join(sorted({_simple(t) for t in failing_tests}))
    compile_errors = sorted({f"{m.group(1)}:{m.group(2).strip()}"
                             for line in output.splitlines() if (m := _COMPILE.match(line))})
    if compile_errors:
        return "compile:" + ";".join(compile_errors)
    for pattern in _MISSING_ARTIFACT:
        if m := pattern.search(output):
            return "dependency:" + m.group(1)
    if m := _UNRESOLVED_DEPS.search(output):
        return "dependency:" + m.group(1)
    if m := _FAILED_GOAL.search(output):
        return f"goal:{m.group(2)}:{m.group(3)}"
    return "unknown"


def error_excerpt(output: str, max_lines: int = MAX_EXCERPT_LINES, max_chars: int = MAX_EXCERPT_CHARS) -> str:
    """The lines worth showing the LLM: Maven errors and root causes, deduplicated.

    Keeps ``[ERROR]`` lines (minus boilerplate), ``Caused by:`` lines (the real
    reason a Spring context failed) and the ``Tests run:`` totals. Paths are
    made repository-relative. Assumes ``output`` is already redacted.
    """
    keep: list[str] = []
    for raw in output.splitlines():
        line = _WORKSPACE.sub("", raw.rstrip())
        if line.startswith("[ERROR]") and not _BOILERPLATE.match(line):
            pass
        elif line.lstrip().startswith("Caused by:") or re.match(r"^\[(?:ERROR|WARNING)\] Tests run: \d+", line):
            line = line.strip()
        else:
            continue
        keep.append(line[:MAX_LINE_CHARS] + ("..." if len(line) > MAX_LINE_CHARS else ""))
    lines = list(dict.fromkeys(keep))[:max_lines]
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars] + "\n[excerpt truncated]"
