import logging
from dataclasses import dataclass
from typing import Optional
import re

import jenkins
from requests.exceptions import RequestException

from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import JenkinsError

logger = logging.getLogger(__name__)

DEFAULT_MAX_LINES = 200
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
    settings = get_settings()
    try:
        server = jenkins.Jenkins(
            settings.jenkins_url,
            username=settings.jenkins_user,
            password=settings.jenkins_api_token,
            timeout=settings.jenkins_timeout,
        )

        target_build = build_number
        if target_build is None:
            last_build = server.get_job_info(job_name).get("lastBuild")
            if not last_build or "number" not in last_build:
                raise JenkinsError(f"No builds found for job '{job_name}'.")
            target_build = int(last_build["number"])

        build_info = server.get_build_info(job_name, target_build)
        raw_console = server.get_build_console_output(job_name, target_build)

    except jenkins.NotFoundException as exc:
        raise JenkinsError(
            f"Job '{job_name}' (build: {build_number or 'latest'}) was not found."
        ) from exc
    except jenkins.JenkinsException as exc:
        raise JenkinsError(f"Jenkins API error: {exc}") from exc
    except RequestException as exc:
        raise JenkinsError(f"Could not reach Jenkins server: {exc}") from exc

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
    )
