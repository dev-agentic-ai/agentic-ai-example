"""Tests for repair/gitrepo.py, using real git on temp repos (no network)."""

import subprocess
from pathlib import Path

import pytest

from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair import gitrepo


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def origin(tmp_path) -> Path:
    """A tiny upstream repo: main with two commits, plus a broken branch."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "dev@test")
    git(repo, "config", "user.name", "dev")
    (repo / "App.java").write_text("class App { int x = 1; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "pom.xml").write_text("<project/>\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add pom")
    git(repo, "checkout", "-q", "-b", "eval/compile-01")
    (repo / "App.java").write_text("class App { int x = ; }\n")
    git(repo, "commit", "-qam", "break it")
    git(repo, "checkout", "-q", "main")
    return repo


@pytest.fixture
def mirror(origin, tmp_path) -> Path:
    return gitrepo.sync_mirror("acme/shop", tmp_path / "mirrors", url=str(origin))


def test_mirror_path_layout_and_validation(tmp_path):
    assert gitrepo.mirror_path("acme/shop", tmp_path) == tmp_path / "acme__shop.git"
    for bad in ["shop", "acme/shop/extra", "../etc", ""]:
        with pytest.raises(SandboxError, match="owner/repo"):
            gitrepo.mirror_path(bad, tmp_path)


def test_sync_mirror_creates_then_updates(origin, mirror):
    assert set(gitrepo.list_branches(mirror)) == {"main", "eval/compile-01"}
    git(origin, "checkout", "-q", "-b", "eval/new")
    gitrepo.sync_mirror("acme/shop", mirror.parent, url=str(origin))
    assert "eval/new" in gitrepo.list_branches(mirror)


def test_auth_env_keeps_the_token_out_of_args_and_config():
    env = gitrepo.github_auth_env("ghp_secret")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert "ghp_secret" not in env["GIT_CONFIG_VALUE_0"]  # base64 inside a basic auth header
    assert gitrepo.github_auth_env(None) == {}


def test_clone_by_branch_and_by_short_sha(origin, mirror, tmp_path):
    by_branch = gitrepo.clone(mirror, "eval/compile-01", root=tmp_path / "sb")
    assert "int x = ;" in (by_branch / "App.java").read_text()
    first = git(origin, "rev-list", "--max-parents=0", "HEAD")
    by_sha = gitrepo.clone(mirror, first[:7], root=tmp_path / "sb")
    assert gitrepo.head(by_sha) == first
    assert not (by_sha / "pom.xml").exists()


def test_clone_errors_are_clear(mirror, tmp_path):
    with pytest.raises(SandboxError, match="mirror_repo.py first"):
        gitrepo.clone(tmp_path / "missing.git", "main")
    with pytest.raises(SandboxError, match="not found in the mirror"):
        gitrepo.clone(mirror, "no-such-branch", root=tmp_path / "sb")
    assert list((tmp_path / "sb").iterdir()) == []  # failed clone leaves nothing behind


def test_checkpoint_rollback_and_diff(mirror, tmp_path):
    wd = gitrepo.clone(mirror, "eval/compile-01", root=tmp_path / "sb")
    base = gitrepo.head(wd)
    assert gitrepo.checkpoint(wd, "nothing yet") == base  # no change, no commit

    (wd / "App.java").write_text("class App { int x = 2; }\n")
    first = gitrepo.checkpoint(wd, "attempt 1")
    assert first != base
    assert gitrepo.changed_files(wd, base) == ["App.java"]
    assert "+class App { int x = 2; }" in gitrepo.diff(wd, base)

    (wd / "App.java").write_text("class App { /* bad */ }\n")
    (wd / "Stray.java").write_text("x")
    gitrepo.rollback(wd, first)
    assert (wd / "App.java").read_text() == "class App { int x = 2; }\n"
    assert not (wd / "Stray.java").exists()


def test_diff_includes_uncommitted_edits(mirror, tmp_path):
    wd = gitrepo.clone(mirror, "main", root=tmp_path / "sb")
    base = gitrepo.head(wd)
    (wd / "pom.xml").write_text("<project><x/></project>\n")
    assert "pom.xml" in gitrepo.changed_files(wd, base)


def test_checkout_files_applies_another_commits_version(origin, mirror, tmp_path):
    wd = gitrepo.clone(mirror, "eval/compile-01", root=tmp_path / "sb")
    gitrepo.checkout_files(wd, "main", ["App.java"])
    assert (wd / "App.java").read_text() == "class App { int x = 1; }\n"


def test_checkpoint_commits_as_the_bot(mirror, tmp_path):
    wd = gitrepo.clone(mirror, "main", root=tmp_path / "sb")
    (wd / "App.java").write_text("changed\n")
    gitrepo.checkpoint(wd, "attempt 1")
    assert git(wd, "log", "-1", "--format=%an <%ae>") == f"{gitrepo.BOT_NAME} <{gitrepo.BOT_EMAIL}>"


def test_commit_diff_and_files_give_the_full_culprit_patch(mirror, tmp_path):
    wd = gitrepo.clone(mirror, "eval/compile-01", root=tmp_path / "sb")
    patch = gitrepo.commit_diff(wd, "eval/compile-01")
    assert patch.startswith("diff --git a/App.java b/App.java")
    assert "-class App { int x = 1; }" in patch and "+class App { int x = ; }" in patch
    assert gitrepo.commit_files(wd, "eval/compile-01") == ["App.java"]


def test_commit_author_is_configurable(mirror, tmp_path):
    wd = gitrepo.clone(mirror, "main", root=tmp_path / "sb", author_name="Repair Bot", author_email="bot@acme.test")
    (wd / "App.java").write_text("changed\n")
    gitrepo.checkpoint(wd, "attempt 1")
    assert git(wd, "log", "-1", "--format=%an <%ae>") == "Repair Bot <bot@acme.test>"
