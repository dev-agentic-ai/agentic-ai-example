#!/usr/bin/env python3
"""mirror_repo.py - create or update a local bare mirror for the repair sandbox.

The Repair Agent and its evals clone from this mirror instead of GitHub:
runs are repeatable, work offline, and no token ends up in a sandbox clone.

Usage:
    uv run python scripts/mirror_repo.py                      # GITHUB_DEFAULT_REPO
    uv run python scripts/mirror_repo.py --repo owner/repo

Uses GITHUB_TOKEN from .env for private repos (passed to git through the
environment for this one command; never written to the mirror's config).
Run it again after new pushes; it fetches only what's new.
"""

import argparse
import logging
import sys

from ci_triage_agent.config import get_settings
from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair import gitrepo


def main(argv=None) -> int:
    settings = get_settings()
    ap = argparse.ArgumentParser(description="Create or update a local bare mirror of a GitHub repo.")
    ap.add_argument("--repo", default=settings.github_default_repo, help="owner/repo (default GITHUB_DEFAULT_REPO)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    try:
        path = gitrepo.sync_mirror(args.repo, settings.repo_mirror_dir, token=settings.github_token)
    except SandboxError as exc:
        print(f"Mirror failed: {exc}", file=sys.stderr)
        return 1
    branches = gitrepo.list_branches(path)
    print(f"Mirror ready: {path} ({len(branches)} branches)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
