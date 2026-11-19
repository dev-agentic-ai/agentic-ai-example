import logging
from typing import Optional

import jenkins
from langchain_core.tools import tool
from requests.exceptions import RequestException

from ci_triage_agent.config import settings

logger = logging.getLogger(__name__)

MAX_LOG_LINES = 200
MAX_LOG_CHARS = 12_000


def _truncate_log(raw_log: str, max_lines: int = MAX_LOG_LINES, max_chars: int = MAX_LOG_CHARS) -> str:
    """Keep the tail of the console log where stack traces and build failures appear."""
    if not raw_log:
        return "[No console output returned]"

    lines = raw_log.splitlines()
    total_lines = len(lines)
    truncated_lines = lines[-max_lines:]
    tail_text = "\n".join(truncated_lines)

    if len(tail_text) > max_chars:
        tail_text = tail_text[-max_chars:]
        header = (
            f"[Log truncated: showing last {max_chars} chars of {total_lines} total lines]\n"
        )
    elif total_lines > max_lines:
        header = (
            f"[Log truncated: showing last {max_lines} of {total_lines} total lines]\n"
        )
    else:
        header = f"[Full log: {total_lines} lines]\n"

    return header + tail_text


@tool
def get_jenkins_logs(job_name: str, build_number: Optional[int] = None) -> str:
    """Fetch build status and truncated console logs for a Jenkins job.

    Args:
        job_name: Exact Jenkins job name (or folder/job path).
        build_number: Specific build number to inspect. If omitted, fetches the latest build.
    """
    try:
        server = jenkins.Jenkins(
            settings.jenkins_url,
            username=settings.jenkins_user,
            password=settings.jenkins_api_token,
            timeout=settings.jenkins_timeout,
        )

        target_build = build_number
        if target_build is None:
            job_info = server.get_job_info(job_name)
            last_build = job_info.get("lastBuild")
            if not last_build or "number" not in last_build:
                return f"Jenkins Error: No builds found for job '{job_name}'."
            target_build = int(last_build["number"])

        build_info = server.get_build_info(job_name, target_build)
        result = build_info.get("result") or "IN_PROGRESS"
        build_url = build_info.get("url", "N/A")

        raw_console = server.get_build_console_output(job_name, target_build)
        trimmed_log = _truncate_log(raw_console)

        return (
            f"Jenkins Job: {job_name}\n"
            f"Build Number: #{target_build}\n"
            f"Build Status: {result}\n"
            f"Build URL: {build_url}\n"
            f"--- CONSOLE OUTPUT ---\n"
            f"{trimmed_log}"
        )

    except jenkins.NotFoundException:
        logger.warning("Jenkins job or build not found: %s #%s", job_name, build_number)
        return f"Jenkins Error: Job '{job_name}' (build: {build_number or 'latest'}) was not found."
    except jenkins.JenkinsException as exc:
        logger.error("Jenkins API error for %s: %s", job_name, exc)
        return f"Jenkins API Error: {exc}"
    except RequestException as exc:
        logger.error("Network error connecting to Jenkins: %s", exc)
        return f"Jenkins Connection Error: Could not reach Jenkins server ({exc})."
    except Exception as exc:
        logger.exception("Unexpected error in get_jenkins_logs")
        return f"Unexpected Jenkins Tool Error: {exc}"