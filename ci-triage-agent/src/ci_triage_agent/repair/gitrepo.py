"""Git operations for the repair sandbox. Runs on the host, never in Docker.

The sandbox clone is a normal git repo, which gives the Repair Agent cheap
save points: an accepted patch is committed (checkpoint), a rejected one is
thrown away (rollback), and the final patch is ``git diff`` against the head
the agent started from.

Clones come from a local bare mirror (``scripts/mirror_repo.py``), so runs and
evals don't depend on GitHub being reachable, and no token ever sits in a
sandbox clone.
"""

import base64
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Sequence

from ci_triage_agent.errors import SandboxError

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 300
BOT_NAME = "ci-triage-bot"
BOT_EMAIL = "ci-triage-bot@users.noreply.github.com"
# The only branches this tool may force-push: its own. Never main, never a human's branch.
FORCE_PUSH_PREFIX = "ci-triage/"
_REPO_NAME = re.compile(r"^[\w\-][\w.\-]*/[\w\-][\w.\-]*$")  # no leading dot: no "..", no hidden dirs


def _git(args: Sequence[str], cwd: Optional[Path] = None, env: Optional[dict] = None,
         timeout: int = GIT_TIMEOUT_S) -> str:
    """Run git and return stdout. Raises SandboxError with git's own message."""
    full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, env=full_env, capture_output=True,
                              text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise SandboxError("git is not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(f"git {args[0]} timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise SandboxError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout


# --------------------------------------------------------------------------
# Mirrors
# --------------------------------------------------------------------------
def mirror_path(repo: str, mirror_dir: Path) -> Path:
    """'owner/repo' -> <mirror_dir>/owner__repo.git"""
    if not _REPO_NAME.match(repo or ""):
        raise SandboxError(f"Repository must look like 'owner/repo', got {repo!r}")
    return Path(mirror_dir) / (repo.replace("/", "__") + ".git")


def github_auth_env(token: Optional[str]) -> dict[str, str]:
    """Env vars that give git a GitHub token for one command.

    Uses GIT_CONFIG_COUNT/KEY/VALUE (git 2.31+), so the token is never written
    to a git config file and never appears in the process list or a URL.
    """
    if not token:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }


def sync_mirror(repo: str, mirror_dir: Path, token: Optional[str] = None,
                url: Optional[str] = None) -> Path:
    """Create the bare mirror of ``repo``, or fetch everything new into it."""
    path = mirror_path(repo, mirror_dir)
    env = github_auth_env(token)
    if path.is_dir():
        _git(["remote", "update", "--prune"], cwd=path, env=env)
        logger.info("Updated mirror %s", path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--mirror", "--quiet", url or f"https://github.com/{repo}.git", str(path)], env=env)
        logger.info("Created mirror %s", path)
    return path


# --------------------------------------------------------------------------
# Sandbox clones
# --------------------------------------------------------------------------
def resolve_ref(workdir: Path, ref: str) -> str:
    """Full SHA for a branch name, a remote branch or a (short) SHA."""
    for candidate in (ref, f"origin/{ref}"):
        try:
            return _git(["rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"], cwd=workdir).strip()
        except SandboxError:
            continue
    raise SandboxError(f"Ref {ref!r} not found in the mirror. The mirror is updated before each repair: "
                       "check the SHA or branch and GitHub access, or run scripts/mirror_repo.py to see "
                       "why the update fails.")


def clone(mirror: Path, ref: str, root: Optional[Path] = None,
          author_name: str = BOT_NAME, author_email: str = BOT_EMAIL) -> Path:
    """Clone the mirror into a new temp folder and check out ``ref`` (detached).

    ``author_name`` / ``author_email`` sign the checkpoint commits, which end up
    in the draft PR (settings REPAIR_GIT_AUTHOR_NAME / _EMAIL).
    """
    if not Path(mirror).is_dir():
        raise SandboxError(f"No local mirror at {mirror}. Run scripts/mirror_repo.py first.")
    if root:
        Path(root).mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="ci-triage-repair-", dir=root))
    try:
        _git(["clone", "--quiet", "--no-checkout", str(mirror), str(workdir)])
        sha = resolve_ref(workdir, ref)
        _git(["checkout", "--quiet", "--detach", sha], cwd=workdir)
        _git(["config", "user.name", author_name], cwd=workdir)
        _git(["config", "user.email", author_email], cwd=workdir)
    except Exception:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    logger.info("Cloned %s at %s into %s", mirror.name, sha[:10], workdir)
    return workdir


def head(workdir: Path) -> str:
    return _git(["rev-parse", "HEAD"], cwd=workdir).strip()


def checkpoint(workdir: Path, message: str) -> str:
    """Commit the working tree as a save point. Returns HEAD (unchanged if nothing to commit)."""
    _git(["add", "-A"], cwd=workdir)
    if _git(["status", "--porcelain"], cwd=workdir).strip():
        _git(["commit", "--quiet", "--no-verify", "-m", message], cwd=workdir)
    return head(workdir)


def rollback(workdir: Path, to_sha: str) -> None:
    """Throw away everything after ``to_sha``: commits, edits and new files."""
    _git(["reset", "--quiet", "--hard", to_sha], cwd=workdir)
    _git(["clean", "-fdq"], cwd=workdir)


def diff(workdir: Path, base_sha: str) -> str:
    """Working tree (including checkpoints) against ``base_sha``."""
    return _git(["diff", "--no-color", "--no-ext-diff", base_sha], cwd=workdir)


def changed_files(workdir: Path, base_sha: str) -> list[str]:
    out = _git(["diff", "--name-only", "--no-color", base_sha], cwd=workdir)
    return [line for line in out.splitlines() if line.strip()]


def commit_diff(workdir: Path, sha: str) -> str:
    """Full patch of one commit, in ``git diff`` format.

    The guardrails need the culprit's complete diff (the revert rule compares
    assertion lines). The triage commit data can't be used for this: the
    GitHub tool cuts each file's patch to 600 characters.
    """
    return _git(["show", "--format=", "--no-color", "--no-ext-diff", resolve_ref(workdir, sha)], cwd=workdir)


def commit_files(workdir: Path, sha: str) -> list[str]:
    """Every file the commit touched (the GitHub tool caps this list at 8)."""
    out = _git(["show", "--format=", "--name-only", "--no-color", resolve_ref(workdir, sha)], cwd=workdir)
    return [line for line in out.splitlines() if line.strip()]


def checkout_files(workdir: Path, sha: str, paths: Sequence[str]) -> None:
    """Take ``paths`` as they are in ``sha``. Used to apply a real fix in the reference check."""
    _git(["checkout", resolve_ref(workdir, sha), "--", *paths], cwd=workdir)


def squash(workdir: Path, base_sha: str, message: str) -> str:
    """Turn the "repair attempt N" checkpoints into one commit on ``base_sha``. Returns its SHA."""
    _git(["reset", "--quiet", "--soft", base_sha], cwd=workdir)
    _git(["commit", "--quiet", "--no-verify", "-m", message], cwd=workdir)
    return head(workdir)


def push(workdir: Path, remote_url: str, branch: str, env: Optional[dict] = None, force: bool = False) -> None:
    """Push HEAD to ``branch``. Force is allowed only on this tool's own branches (FORCE_PUSH_PREFIX)."""
    if force and not branch.startswith(FORCE_PUSH_PREFIX):
        raise SandboxError(f"refusing to force-push {branch!r}: only {FORCE_PUSH_PREFIX}* branches may be overwritten")
    _git(["push", "--quiet", *(["--force"] if force else []), remote_url, f"HEAD:refs/heads/{branch}"],
         cwd=workdir, env=env)


def list_branches(repo_path: Path) -> list[str]:
    return _git(["for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd=repo_path).split()


def remove(workdir: Path) -> None:
    shutil.rmtree(workdir, ignore_errors=True)
