"""Where patches are built: a temp git clone on the host plus Maven in Docker.

``Sandbox`` is the interface the repair graph depends on (think Spring
interface + test double): ``DockerSandbox`` is the real one, tests use a fake.

How one build runs::

    host temp clone ──(read-only)──> /src ──cp──> /work ──> mvn -B [-o] package
                                                            │
                     host temp dir <── /reports <── target/surefire-reports

- The source is mounted read-only, and Maven builds a fresh copy of it inside
  the container. A build or test can't change the code it's verifying, and
  every build starts clean (Jenkins runs "clean package").
- Offline builds get ``--network none``: code the LLM wrote never runs with
  internet access. Only builds of human-written code (baseline, cache warm-up)
  and ``prefetch`` (download only, after a pom.xml change) go online.
- The container gets no environment variables, so no secrets.
- Least privilege: all Linux capabilities dropped, read-only root filesystem
  (Maven writes only to tmpfs mounts, the Maven cache volume and /reports),
  no privilege escalation, memory/CPU/process limits.
- The Maven cache is a named Docker volume shared between runs.
"""

import logging
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, Protocol, Sequence

from ci_triage_agent.agent.security import redact_secrets
from ci_triage_agent.config import Settings, get_settings
from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair import gitrepo
from ci_triage_agent.repair.reports import (
    error_excerpt,
    error_signature,
    failing_tests_from_console,
    parse_surefire,
)
from ci_triage_agent.repair.schema import BuildResult

logger = logging.getLogger(__name__)

# Output that means "the build couldn't run", not "the code is wrong".
# Such a result is marked infra_error and doesn't use up a repair attempt.
INFRA_MARKERS = (
    "Cannot connect to the Docker daemon",
    "in offline mode",                       # offline build hit an artifact missing from the cache
    "has not been downloaded from it before",
    "Could not transfer artifact",           # network problem during an online build
    "Unknown host",
    "No space left on device",
)
DOCKER_EXIT_CODES = {125, 126, 127}         # docker run itself failed / command not runnable


class Sandbox(Protocol):
    def prepare(self, repo: str, ref: str) -> str:
        """Clone ``repo`` at ``ref`` (branch or SHA) into a new workdir; return its path."""

    def head(self, workdir: str) -> str: ...

    def run_build(self, workdir: str, online: bool) -> BuildResult: ...

    def prefetch(self, workdir: str) -> BuildResult:
        """Online, download-only (dependency:go-offline). Run after the agent changes pom.xml."""

    def checkpoint(self, workdir: str, message: str) -> str: ...

    def rollback(self, workdir: str, to_sha: str) -> None: ...

    def diff(self, workdir: str, base_sha: str) -> str: ...

    def changed_files(self, workdir: str, base_sha: str) -> list[str]: ...

    def commit_diff(self, workdir: str, sha: str) -> str:
        """Full diff of one commit (the culprit), from the clone's own history."""

    def commit_files(self, workdir: str, sha: str) -> list[str]: ...

    def cleanup(self, workdir: str) -> None: ...


Runner = Callable[..., subprocess.CompletedProcess]


def maven_script(goals: Sequence[str], online: bool) -> str:
    """Shell run inside the container. Always copies reports out, keeps Maven's exit code.

    /work is a tmpfs (see ``docker_command``). ``cp -a`` would try to keep the
    files' owner, which needs CAP_CHOWN; the container has no capabilities.
    """
    mvn = ["mvn", "-B", "-ntp", "-Dstyle.color=never", *([] if online else ["-o"]), *goals]
    return (
        "cp -r --preserve=mode,timestamps /src/. /work/ && cd /work && "
        f"{' '.join(shlex.quote(a) for a in mvn)}; rc=$?; "
        "cp -r target/surefire-reports/. /reports/ 2>/dev/null; exit $rc"
    )


def docker_command(*, workdir: str, reports_dir: str, name: str, online: bool,
                   goals: Sequence[str], settings: Settings) -> list[str]:
    return [
        "docker", "run", "--rm", "--name", name,
        *([] if online else ["--network", "none"]),
        "--memory", settings.sandbox_memory,
        "--cpus", settings.sandbox_cpus,
        "--pids-limit", "1024",
        "--security-opt", "no-new-privileges",
        "--cap-drop", "ALL",
        "--read-only",
        "--tmpfs", f"/work:rw,exec,size={settings.sandbox_work_tmpfs}",
        "--tmpfs", f"/tmp:rw,exec,size={settings.sandbox_tmp_tmpfs}",
        "-v", f"{workdir}:/src:ro",
        "-v", f"{reports_dir}:/reports",
        "-v", f"{settings.sandbox_m2_volume}:/root/.m2",
        settings.sandbox_image,
        "sh", "-c", maven_script(goals, online),
    ]  # no -e/--env on purpose: the container gets no secrets


def is_infra_failure(exit_code: int, output: str) -> bool:
    """Only a failed build can be an infra failure: a green build may print warnings too."""
    if exit_code == 0:
        return False
    return exit_code in DOCKER_EXIT_CODES or any(m in output for m in INFRA_MARKERS)


class DockerSandbox:
    """Real sandbox. ``runner`` is injectable so tests never start Docker."""

    def __init__(self, settings: Optional[Settings] = None, runner: Runner = subprocess.run):
        self.settings = settings or get_settings()
        self.runner = runner

    # --- git side (host) ---
    def prepare(self, repo: str, ref: str) -> str:
        mirror = self._fresh_mirror(repo)
        return str(gitrepo.clone(mirror, ref, root=self.settings.sandbox_root,
                                 author_name=self.settings.repair_git_author_name,
                                 author_email=self.settings.repair_git_author_email))

    def _fresh_mirror(self, repo: str) -> Path:
        """Update the local mirror before cloning from it (REPAIR_MIRROR_SYNC).

        A real failure is a commit pushed after the last update, and a stale
        branch head would test old code ("already fixed" by mistake). This
        fetches git history only: no code is built or run, so the rule that
        patched code never runs online still holds. If the fetch fails
        (offline, GitHub down), carry on with the mirror as it is: a commit
        that's really missing then fails with a clear error.
        """
        if self.settings.repair_mirror_sync:
            try:
                gitrepo.sync_mirror(repo, self.settings.repo_mirror_dir, token=self.settings.github_token)
            except SandboxError as exc:
                logger.warning("Couldn't update the mirror of %s, using it as it is: %s", repo, exc)
        return gitrepo.mirror_path(repo, self.settings.repo_mirror_dir)

    def head(self, workdir: str) -> str:
        return gitrepo.head(Path(workdir))

    def checkpoint(self, workdir: str, message: str) -> str:
        return gitrepo.checkpoint(Path(workdir), message)

    def rollback(self, workdir: str, to_sha: str) -> None:
        gitrepo.rollback(Path(workdir), to_sha)

    def diff(self, workdir: str, base_sha: str) -> str:
        return gitrepo.diff(Path(workdir), base_sha)

    def changed_files(self, workdir: str, base_sha: str) -> list[str]:
        return gitrepo.changed_files(Path(workdir), base_sha)

    def commit_diff(self, workdir: str, sha: str) -> str:
        return gitrepo.commit_diff(Path(workdir), sha)

    def commit_files(self, workdir: str, sha: str) -> list[str]:
        return gitrepo.commit_files(Path(workdir), sha)

    def cleanup(self, workdir: str) -> None:
        gitrepo.remove(Path(workdir))

    # --- Maven side (Docker) ---
    def run_build(self, workdir: str, online: bool) -> BuildResult:
        return self._maven(workdir, online, self.settings.sandbox_maven_goals.split())

    def prefetch(self, workdir: str) -> BuildResult:
        return self._maven(workdir, True, ["dependency:go-offline"])

    def _maven(self, workdir: str, online: bool, goals: Sequence[str]) -> BuildResult:
        timeout = self.settings.sandbox_build_timeout_s
        name = f"ci-triage-{uuid.uuid4().hex[:12]}"
        if self.settings.sandbox_root:
            Path(self.settings.sandbox_root).mkdir(parents=True, exist_ok=True)
        reports = Path(tempfile.mkdtemp(prefix="ci-triage-reports-", dir=self.settings.sandbox_root))
        cmd = docker_command(workdir=workdir, reports_dir=str(reports), name=name, online=online,
                             goals=goals, settings=self.settings)
        logger.info("Sandbox build (%s): mvn %s", "online" if online else "offline", " ".join(goals))
        started = time.monotonic()
        try:
            try:
                proc = self.runner(cmd, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                self.runner(["docker", "kill", name], capture_output=True, text=True, timeout=60)
                return BuildResult(passed=False, exit_code=-1, error_excerpt=f"Build timed out after {timeout}s",
                                   error_signature="timeout", infra_error=True,
                                   seconds=time.monotonic() - started)
            except FileNotFoundError as exc:
                raise SandboxError("docker is not installed or not on PATH") from exc
            return self._result(proc, reports, time.monotonic() - started)
        finally:
            shutil.rmtree(reports, ignore_errors=True)

    @staticmethod
    def _result(proc: subprocess.CompletedProcess, reports: Path, seconds: float) -> BuildResult:
        output = redact_secrets((proc.stdout or "") + "\n" + (proc.stderr or ""))
        counts, failing = parse_surefire(reports)
        infra = is_infra_failure(proc.returncode, output)
        passed = proc.returncode == 0 and not infra and counts.failed == 0
        if passed:
            failing = []  # flaky tests that passed on rerun aren't failures
        elif not failing:
            failing = failing_tests_from_console(output)
        return BuildResult(
            passed=passed,
            exit_code=proc.returncode,
            counts=counts,
            failing_tests=failing,
            error_excerpt="" if passed else error_excerpt(output),
            error_signature="" if passed else ("infra" if infra else error_signature(output, failing)),
            seconds=round(seconds, 2),
            infra_error=infra,
        )
