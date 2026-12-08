import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Optional

import jenkins
from requests.exceptions import RequestException

from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import JenkinsError

logger = logging.getLogger(__name__)

DEFAULT_MAX_LINES = 200
MAX_BUILDS_TO_SCAN = 20  # later_green_build looks at most this many newer builds
CHARS_PER_LINE_BUDGET = 120  # 200 lines -> 12,000 chars, the previous fixed limit

_NOISE = re.compile(r"^(Progress \(\d+\):|Download(ing|ed) from )")


@dataclass(frozen=True)
class JenkinsBuild:
    job_name: str
    build_number: int
    status: str  # SUCCESS, FAILURE, UNSTABLE, ABORTED, IN_PROGRESS
    url: str
    log: str
    log_truncated: bool
    commit_sha: Optional[str] = None  # commit Jenkins checked out and built; None if not recorded
    branch: Optional[str] = None  # branch Jenkins built, e.g. "main" or "eval/compile-02"; None if not recorded
    # The whole console (noise dropped, NOT truncated), for the error signature the repair
    # compares with its sandbox. Never put into the graph state or sent to an LLM.
    full_log: str = field(default="", repr=False)


def _built_sha(build_info: dict) -> Optional[str]:
    """SHA of the commit Jenkins built, from the git plugin's BuildData action.

    A pipeline that checks out more than one repository (for example a shared
    library) has one BuildData entry per checkout. The first one is the job's own
    SCM checkout, which is the commit we want.
    """
    for action in build_info.get("actions") or []:
        if not isinstance(action, dict):
            continue
        sha = (action.get("lastBuiltRevision") or {}).get("SHA1")
        if sha:
            return sha
    return None


def _built_branch(build_info: dict) -> Optional[str]:
    """Branch of the commit Jenkins built, from the same BuildData action as ``_built_sha``.

    The git plugin records it as a remote ref (``refs/remotes/origin/eval/compile-02``);
    this returns the plain branch name (``eval/compile-02``).
    """
    for action in build_info.get("actions") or []:
        if not isinstance(action, dict):
            continue
        revision = action.get("lastBuiltRevision") or {}
        if not revision.get("SHA1"):
            continue
        branches = revision.get("branch") or []
        name = branches[0].get("name") if branches and isinstance(branches[0], dict) else None
        return _short_branch(name) if name else None
    return None


def _short_branch(name: str) -> str:
    for prefix in ("refs/remotes/origin/", "refs/heads/", "origin/"):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _server() -> jenkins.Jenkins:
    settings = get_settings()
    return jenkins.Jenkins(
        settings.jenkins_url,
        username=settings.jenkins_user,
        password=settings.jenkins_api_token,
        timeout=settings.jenkins_timeout,
    )


@contextmanager
def _jenkins_errors(not_found: str) -> Iterator[None]:
    """Turn python-jenkins and network errors into JenkinsError."""
    try:
        yield
    except jenkins.NotFoundException as exc:
        raise JenkinsError(not_found) from exc
    except jenkins.JenkinsException as exc:
        raise JenkinsError(f"Jenkins API error: {exc}") from exc
    except RequestException as exc:
        raise JenkinsError(f"Could not reach Jenkins server: {exc}") from exc


def _drop_noise(raw_log: str) -> str:
    lines = (ln for ln in raw_log.splitlines() if ln.strip() and not _NOISE.match(ln))
    return "\n".join(lines)

def _truncate_log(raw_log: str, max_lines: int) -> tuple[str, bool]:
    """Keep the tail of the console log, where stack traces and failures appear.

    Returns the text and whether anything was cut off.
    """
    if not raw_log:
        return "[No console output returned]", False

    max_chars = max_lines * CHARS_PER_LINE_BUDGET
    lines = raw_log.splitlines()
    total_lines = len(lines)
    tail_text = "\n".join(lines[-max_lines:])

    if len(tail_text) > max_chars:
        header = f"[Log truncated: showing last {max_chars} chars of {total_lines} total lines]\n"
        return header + tail_text[-max_chars:], True
    if total_lines > max_lines:
        header = f"[Log truncated: showing last {max_lines} of {total_lines} total lines]\n"
        return header + tail_text, True
    return f"[Full log: {total_lines} lines]\n" + tail_text, False


def get_jenkins_logs(
    job_name: str,
    build_number: Optional[int] = None,
    max_lines: int = DEFAULT_MAX_LINES,
) -> JenkinsBuild:
    """Fetch build status and the (truncated) console log for a Jenkins job.

    If ``build_number`` is omitted the latest build is used.
    Raises ``JenkinsError`` on any failure.
    """
    with _jenkins_errors(f"Job '{job_name}' (build: {build_number or 'latest'}) was not found."):
        server = _server()

        target_build = build_number
        if target_build is None:
            last_build = server.get_job_info(job_name).get("lastBuild")
            if not last_build or "number" not in last_build:
                raise JenkinsError(f"No builds found for job '{job_name}'.")
            target_build = int(last_build["number"])

        build_info = server.get_build_info(job_name, target_build)
        raw_console = server.get_build_console_output(job_name, target_build)

    raw_console_filter = _drop_noise(raw_log=raw_console)
    log, truncated = _truncate_log(raw_console_filter, max_lines)
    return JenkinsBuild(
        job_name=job_name,
        build_number=target_build,
        status=build_info.get("result") or "IN_PROGRESS",
        url=build_info.get("url", ""),
        log=log,
        log_truncated=truncated,
        commit_sha=_built_sha(build_info),
        branch=_built_branch(build_info),
        full_log=raw_console_filter,
    )


def later_green_build(job_name: str, after_build: int, branch: Optional[str]) -> Optional[int]:
    """Number of a SUCCESS build newer than ``after_build`` on the same branch, else None.

    Used to skip a repair someone already made: if a later build of the same
    branch passed, the failure is fixed. Builds of other branches don't count
    (one job can build many branches, like Student-APP-CI's eval/* branches).
    With ``branch`` unknown, any later green build counts: that errs towards
    *not* repairing, the safe side. Scans at most MAX_BUILDS_TO_SCAN builds,
    newest first. Raises ``JenkinsError`` on any failure.
    """
    with _jenkins_errors(f"Job '{job_name}' was not found."):
        server = _server()
        builds = server.get_job_info(job_name).get("builds") or []
        newer = sorted((b["number"] for b in builds if isinstance(b, dict) and b.get("number", 0) > after_build),
                       reverse=True)
        for number in newer[:MAX_BUILDS_TO_SCAN]:
            info = server.get_build_info(job_name, number)
            if info.get("result") != "SUCCESS":
                continue
            if branch and _built_branch(info) != branch:
                continue
            return number
    return None
