import logging
from typing import Optional

from github import Auth, Github, GithubException, UnknownObjectException

from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import GitHubError

logger = logging.getLogger(__name__)

MAX_PATCH_CHARS_PER_FILE = 600
MAX_FILES_PER_COMMIT = 8
MAX_MESSAGE_CHARS = 300
MAX_COMMITS = 15


def get_latest_commits(
    repo_name: Optional[str] = None,
    branch: Optional[str] = None,
    count: int = 10,
    sha: Optional[str] = None,
) -> list[dict]:
    """Return recent commits with changed files and truncated diffs.

    Each commit is a dict: sha, message, author, date, files. Each file is a
    dict: filename, status, additions, deletions, patch.

    ``repo_name`` is 'owner/repo' and falls back to GITHUB_DEFAULT_REPO.
    ``sha`` starts the history at that commit (newest first), so the window is
    the commits leading up to it rather than today's branch head. It takes
    precedence over ``branch``.
    Raises ``GitHubError`` on any failure, including a SHA GitHub doesn't know.
    """
    settings = get_settings()
    target_repo = (repo_name or settings.github_default_repo).strip()
    if not target_repo:
        raise GitHubError("No repository provided and GITHUB_DEFAULT_REPO is not configured.")

    safe_count = max(1, min(count, MAX_COMMITS))
    ref = sha or branch

    try:
        gh = Github(auth=Auth.Token(settings.github_token), timeout=15)
        repo = gh.get_repo(target_repo)
        paginated = repo.get_commits(sha=ref) if ref else repo.get_commits()

        commits: list[dict] = []
        for commit in paginated[:safe_count]:
            author = commit.commit.author if commit.commit else None
            files = []
            for f in (commit.files or [])[:MAX_FILES_PER_COMMIT]:
                patch = f.patch or ""
                if len(patch) > MAX_PATCH_CHARS_PER_FILE:
                    patch = patch[:MAX_PATCH_CHARS_PER_FILE] + "..."
                files.append(
                    {
                        "filename": f.filename,
                        "status": f.status,
                        "additions": f.additions,
                        "deletions": f.deletions,
                        "patch": patch,
                    }
                )
            commits.append(
                {
                    "sha": commit.sha,
                    "message": (commit.commit.message or "").strip()[:MAX_MESSAGE_CHARS],
                    "author": author.name if author else "Unknown",
                    "date": author.date.isoformat() if author and author.date else "",
                    "files": files,
                }
            )
        return commits

    except UnknownObjectException as exc:
        raise GitHubError(f"Repository '{target_repo}' or ref '{ref}' was not found.") from exc
    except GithubException as exc:
        detail = exc.data.get("message", str(exc)) if isinstance(exc.data, dict) else str(exc)
        raise GitHubError(f"GitHub API error ({exc.status}): {detail}") from exc
