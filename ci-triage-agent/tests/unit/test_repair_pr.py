"""Tests for repair/pr.py: real git (sandbox clone -> local bare "GitHub" remote), fake GitHub API."""

import subprocess
from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair import gitrepo
from ci_triage_agent.repair.pr import BOT_LABEL, PrRequest, branch_name, open_draft_pr, pr_body, pr_title
from ci_triage_agent.repair.schema import Attempt, BuildResult, RepairResult, TestCounts

from repair_fakes import BAD_LINE, BRANCH, GOOD_LINE, REPO, TEST, git, make_student_repo


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.data = status, {"message": message}


class FakePR:
    def __init__(self, number, head, base, title, draft, fail_labels=False):
        self.number, self.head, self.base, self.title, self.draft = number, head, base, title, draft
        self.html_url = f"https://github.com/{REPO}/pull/{number}"
        self.labels: list[str] = []
        self.fail_labels = fail_labels

    def add_to_labels(self, *labels):
        if self.fail_labels:
            raise ApiError(403, "Resource not accessible by integration")
        self.labels += labels


class FakeRepo:
    default_branch = "main"

    def __init__(self, drafts=True, fail_labels=False, create_error=None):
        self.prs: list[FakePR] = []
        self.created: list[dict] = []
        self.drafts, self.fail_labels, self.create_error = drafts, fail_labels, create_error

    def get_pulls(self, state, head):
        return [p for p in self.prs if f"{REPO.split('/')[0]}:{p.head}" == head]

    def create_pull(self, title, body, head, base, draft):
        self.created.append({"title": title, "body": body, "head": head, "base": base, "draft": draft})
        if self.create_error:
            raise self.create_error
        if draft and not self.drafts:
            raise ApiError(422, "Draft pull requests are not supported in this repository.")
        pr = FakePR(len(self.prs) + 1, head, base, title, draft, self.fail_labels)
        self.prs.append(pr)
        return pr


class FakeGitHub:
    def __init__(self, repo: FakeRepo):
        self.repo, self.tokens = repo, []

    def factory(self, token):
        self.tokens.append(token)
        return self

    def get_repo(self, name):
        assert name == REPO
        return self.repo


@pytest.fixture
def world(tmp_path):
    mirrors, culprit = make_student_repo(tmp_path)
    workdir = gitrepo.clone(gitrepo.mirror_path(REPO, mirrors), BRANCH, root=tmp_path / "sb",
                            author_name="ci-triage-bot", author_email="bot@test")
    path = workdir / TEST
    path.write_text(path.read_text().replace(BAD_LINE, BAD_LINE.replace("Birudeo", "Jon")))
    gitrepo.checkpoint(workdir, "repair attempt 1")                  # a wrong first try...
    path.write_text(path.read_text().replace("Jon", "John"))
    gitrepo.checkpoint(workdir, "repair attempt 2")                  # ...and the verified fix
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    return {"workdir": workdir, "base": culprit, "remote": remote,
            "settings": Settings(_env_file=None, GITHUB_PR_TOKEN="github_pat_" + "x" * 30)}


def request(world, **overrides):
    result = RepairResult(
        status="fixed", reason="verified on attempt 2", diff=gitrepo.diff(world["workdir"], world["base"]),
        files_changed=[TEST], allowed_paths=[TEST], base_sha=world["base"],
        baseline=BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1),
                             error_signature="tests:StudentControllerTest#getById"),
        final_build=BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4)),
        attempts=[Attempt(number=1), Attempt(number=2)], reasoning="Revert the expected name to John.",
        tokens=9000, seconds=41.0)
    base = dict(repo=REPO, base_branch=BRANCH, workdir=str(world["workdir"]), job="Student-APP-CI", build=17,
                build_url="http://jenkins/job/Student-APP-CI/17/", culprit_sha=world["base"],
                culprit_message="resolved import issue.", root_cause="The culprit changed the expected name.",
                result=result)
    return PrRequest(**{**base, **overrides})


def open_pr(world, gh, **overrides):
    return open_draft_pr(request(world, **overrides), settings=world["settings"], github_factory=gh.factory,
                         push_url=str(world["remote"]))


# ---------- happy path ----------

def test_opens_a_draft_pr_with_one_clean_commit(world):
    gh = FakeGitHub(FakeRepo())
    outcome = open_pr(world, gh)
    branch = branch_name("Student-APP-CI", 17, world["base"])
    assert outcome.url == f"https://github.com/{REPO}/pull/1" and outcome.created and outcome.draft
    assert outcome.branch == branch == f"ci-triage/student-app-ci-17-{world['base'][:7]}"

    created = gh.repo.created[0]
    assert (created["head"], created["base"], created["draft"]) == (branch, BRANCH, True)
    assert created["title"] == "Fix Student-APP-CI #17: Revert the expected name to John."
    assert gh.repo.prs[0].labels == [BOT_LABEL]
    assert gh.tokens == [world["settings"].github_pr_token]

    remote = world["remote"]
    log = git(remote, "log", "--format=%an|%s", f"{branch}").splitlines()
    assert log[0] == "ci-triage-bot|Fix Student-APP-CI #17: Revert the expected name to John."
    assert len(log) == 3                                           # base, culprit, one squashed fix
    assert git(remote, "rev-parse", f"{branch}~1") == world["base"]
    assert GOOD_LINE in git(remote, "show", f"{branch}:{TEST}")


def test_body_states_the_relation_to_the_culprit(world):
    from ci_triage_agent.repair.schema import CulpritRelation
    result = request(world).result.model_copy(update={"culprit_relations": [
        CulpritRelation(path=TEST, kind="restores", assertion=True, lines=1)]})
    body = pr_body(request(world, result=result), world["settings"])
    assert (f"- **Relation to the culprit:** Restores the assertion in `StudentControllerTest.java` to its value "
            f"before `{world['base'][:7]}` changed it.") in body
    assert "Relation to the culprit" not in pr_body(request(world), world["settings"])   # nothing to claim


def test_body_has_evidence_scope_and_review_notice(world):
    body = pr_body(request(world), world["settings"])
    for part in ("Review required before merging", "http://jenkins/job/Student-APP-CI/17/",
                 "| Tests run | 4 | 4 |", "| Failed | 1 | 0 |", "`tests:StudentControllerTest#getById`",
                 f"Edit scope: `{TEST}`", "2 attempt(s), 9,000 tokens", "```diff", "offline"):
        assert part in body, part


def test_second_run_reuses_the_open_pr(world):
    gh = FakeGitHub(FakeRepo())
    first = open_pr(world, gh)
    second = open_pr(world, gh)
    assert second.url == first.url and not second.created and len(gh.repo.created) == 1


def test_drafts_unavailable_falls_back_to_a_marked_normal_pr(world):
    gh = FakeGitHub(FakeRepo(drafts=False))
    outcome = open_pr(world, gh)
    assert outcome.url and not outcome.draft
    assert gh.repo.created[-1]["title"].startswith("[Draft] Fix Student-APP-CI #17")


def test_label_failure_does_not_fail_the_pr(world):
    outcome = open_pr(world, FakeGitHub(FakeRepo(fail_labels=True)))
    assert outcome.url and outcome.error is None


def test_unknown_base_branch_uses_the_default_branch(world):
    gh = FakeGitHub(FakeRepo())
    subprocess.run(["git", "push", "-q", str(world["remote"]), f"{world['base']}:refs/heads/main"],
                   cwd=world["workdir"], check=True)
    open_pr(world, gh, base_branch=None)
    assert gh.repo.created[0]["base"] == "main"


# ---------- not opened ----------

def test_no_token_skips(world):
    outcome = open_draft_pr(request(world), settings=Settings(_env_file=None), github_factory=None)
    assert outcome.skipped == "GITHUB_PR_TOKEN isn't set" and outcome.url is None


def test_unfixed_result_skips(world):
    unfixed = RepairResult(status="not_fixed", reason="no luck")
    outcome = open_pr(world, FakeGitHub(FakeRepo()), result=unfixed)
    assert outcome.skipped == "no verified fix to propose"


def test_github_errors_become_an_outcome_and_never_leak_the_token(world):
    token = world["settings"].github_pr_token
    error = ApiError(403, f"Bad credentials for {token}")
    outcome = open_pr(world, FakeGitHub(FakeRepo(create_error=error)))
    assert outcome.url is None and outcome.error.startswith("GitHub API error (403)")
    assert token not in outcome.error


def test_push_failure_becomes_an_outcome(world):
    outcome = open_draft_pr(request(world), settings=world["settings"], github_factory=FakeGitHub(FakeRepo()).factory,
                            push_url=str(world["remote"].parent / "missing.git"))
    assert outcome.url is None and "SandboxError" in outcome.error


# ---------- names and the force-push guard ----------

@pytest.mark.parametrize("job, build, expected", [
    ("Student-APP-CI", 17, "ci-triage/student-app-ci-17-abcdef1"),
    ("folder/My Job!", None, "ci-triage/folder-my-job-x-abcdef1"),
    ("...", 3, "ci-triage/job-3-abcdef1"),
])
def test_branch_names(job, build, expected):
    assert branch_name(job, build, "abcdef1234") == expected


def test_force_push_only_on_own_branches(world):
    with pytest.raises(SandboxError, match="refusing to force-push 'main'"):
        gitrepo.push(world["workdir"], str(world["remote"]), "main", force=True)


def test_long_titles_are_capped(world):
    long = request(world).result.model_copy(update={"reasoning": "x" * 300})
    assert len(pr_title(request(world, result=long))) <= 120
