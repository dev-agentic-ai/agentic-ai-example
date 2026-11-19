import logging
from typing import Optional

from github import Auth, Github, GithubException, UnknownObjectException
from langchain_core.tools import tool

from ci_triage_agent.config import settings

logger = logging.getLogger(__name__)

MAX_PATCH_CHARS_PER_FILE = 600
MAX_FILES_PER_COMMIT = 8


@tool
def get_latest_commits(
    repo_name: Optional[str] = None,
    branch: Optional[str] = None,
    count: int = 5,
) -> str:
    """Fetch recent commits and changed files from a GitHub repository.

    Args:
        repo_name: Full repository name in 'owner/repo' format. Falls back to configured default repo.
        branch: Branch name or SHA to inspect (defaults to repository's default branch).
        count: Number of recent commits to retrieve (clamped between 1 and 15).
    """
    target_repo = (repo_name or settings.github_default_repo).strip()
    if not target_repo:
        return "GitHub Error: No repository provided and GITHUB_DEFAULT_REPO is not configured."

    safe_count = max(1, min(count, 15))

    try:
        auth = Auth.Token(settings.github_token)
        gh = Github(auth=auth, timeout=15)

        repo = gh.get_repo(target_repo)
        commits_paginated = (
            repo.get_commits(sha=branch) if branch else repo.get_commits()
        )

        entries: list[str] = []
        for commit in commits_paginated[:safe_count]:
            author_name = (
                commit.commit.author.name
                if commit.commit and commit.commit.author
                else "Unknown"
            )
            author_email = (
                commit.commit.author.email
                if commit.commit and commit.commit.author
                else "N/A"
            )
            timestamp = (
                commit.commit.author.date.isoformat()
                if commit.commit and commit.commit.author and commit.commit.author.date
                else "N/A"
            )
            message = commit.commit.message.strip() if commit.commit else ""

            file_summaries: list[str] = []
            for f in (commit.files or [])[:MAX_FILES_PER_COMMIT]:
                patch_snippet = ""
                if f.patch:
                    trimmed_patch = f.patch[:MAX_PATCH_CHARS_PER_FILE]
                    suffix = "..." if len(f.patch) > MAX_PATCH_CHARS_PER_FILE else ""
                    patch_snippet = f"\n      Diff:\n{trimmed_patch}{suffix}"
                file_summaries.append(
                    f"    - {f.filename} ({f.status}, +{f.additions}/-{f.deletions}){patch_snippet}"
                )

            files_block = "\n".join(file_summaries) if file_summaries else "    - [No file diff data]"

            entries.append(
                f"Commit: {commit.sha[:10]} (full: {commit.sha})\n"
                f"Author: {author_name} <{author_email}>\n"
                f"Date: {timestamp}\n"
                f"Message: {message}\n"
                f"Changed Files:\n{files_block}"
            )

        if not entries:
            return f"GitHub Info: No commits found in '{target_repo}'."

        header = f"Repository: {target_repo} (branch: {branch or repo.default_branch})\n"
        return header + "\n" + ("\n" + "-" * 40 + "\n").join(entries)

    except UnknownObjectException:
        logger.warning("GitHub repo or branch not found: %s (branch=%s)", target_repo, branch)
        return f"GitHub Error: Repository '{target_repo}' or branch '{branch}' was not found."
    except GithubException as exc:
        logger.error("GitHub API error for %s: %s", target_repo, exc)
        detail = exc.data.get("message", str(exc)) if isinstance(exc.data, dict) else str(exc)
        return f"GitHub API Error ({exc.status}): {detail}"
    except Exception as exc:
        logger.exception("Unexpected error in get_latest_commits")
        return f"Unexpected GitHub Tool Error: {exc}"