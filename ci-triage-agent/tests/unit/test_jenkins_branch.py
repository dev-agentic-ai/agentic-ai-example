"""Tests for the Jenkins additions used by the Repair Agent: built branch and later green builds."""

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError

from ci_triage_agent.errors import JenkinsError
from ci_triage_agent.tools import jenkins_tool
from ci_triage_agent.tools.jenkins_tool import _built_branch, later_green_build

SHA = "162a90ab59c722e273c0952b14ad21a37e9d9918"


def build_info(result="FAILURE", branch="refs/remotes/origin/eval/compile-02", sha=SHA):
    revision = {"SHA1": sha, "branch": [{"SHA1": sha, "name": branch}] if branch else []}
    return {"result": result, "url": "http://j/x/",
            "actions": [{"_class": "hudson.model.CauseAction"},
                        {"_class": "hudson.plugins.git.util.BuildData", "lastBuiltRevision": revision}]}


# ---------- _built_branch ----------

@pytest.mark.parametrize("name, expected", [
    ("refs/remotes/origin/eval/compile-02", "eval/compile-02"),
    ("origin/main", "main"),
    ("refs/heads/feature/x", "feature/x"),
    ("main", "main"),
])
def test_built_branch_strips_remote_prefixes(name, expected):
    assert _built_branch(build_info(branch=name)) == expected


@pytest.mark.parametrize("info", [{}, {"actions": []}, {"actions": [{"lastBuiltRevision": None}]},
                                  build_info(branch=None)])
def test_built_branch_missing(info):
    assert _built_branch(info) is None


def test_built_branch_takes_the_same_checkout_as_the_sha():
    shared_lib = {"lastBuiltRevision": {"SHA1": "f" * 40, "branch": [{"name": "origin/lib-main"}]}}
    info = build_info()
    info["actions"].append(shared_lib)
    assert _built_branch(info) == "eval/compile-02"


# ---------- get_jenkins_logs returns the branch ----------

def test_get_jenkins_logs_returns_branch(monkeypatch):
    class FakeServer:
        def __init__(self, *a, **k):
            pass

        def get_build_info(self, job, number):
            return build_info()

        def get_build_console_output(self, job, number):
            return "[ERROR] boom"

    monkeypatch.setattr(jenkins_tool.jenkins, "Jenkins", FakeServer)
    build = jenkins_tool.get_jenkins_logs("job", 17)
    assert build.branch == "eval/compile-02" and build.commit_sha == SHA


def test_jenkins_build_branch_is_optional_for_existing_callers():
    build = jenkins_tool.JenkinsBuild(job_name="j", build_number=1, status="FAILURE", url="", log="",
                                      log_truncated=False)
    assert build.branch is None


# ---------- later_green_build ----------

class FakeJenkins:
    """Job with builds 17..24; per-build result and branch are configurable."""

    def __init__(self, builds: dict[int, tuple[str, str]], error: Exception | None = None):
        self.builds, self.error, self.fetched = builds, error, []

    def __call__(self, *args, **kwargs):  # stands in for the jenkins.Jenkins constructor
        return self

    def get_job_info(self, job):
        if self.error:
            raise self.error
        return {"builds": [{"number": n, "url": f"http://j/{n}/"} for n in sorted(self.builds, reverse=True)]}

    def get_build_info(self, job, number):
        self.fetched.append(number)
        result, branch = self.builds[number]
        return build_info(result=result, branch=f"refs/remotes/origin/{branch}")


@pytest.fixture
def fake(monkeypatch):
    def install(builds, error=None):
        server = FakeJenkins(builds, error)
        monkeypatch.setattr(jenkins_tool.jenkins, "Jenkins", server)
        return server
    return install


def test_later_green_build_on_the_same_branch(fake):
    fake({17: ("FAILURE", "eval/a"), 18: ("SUCCESS", "eval/a")})
    assert later_green_build("job", 17, "eval/a") == 18


def test_green_builds_of_other_branches_do_not_count(fake):
    fake({17: ("FAILURE", "eval/a"), 18: ("SUCCESS", "eval/b"), 19: ("FAILURE", "eval/a")})
    assert later_green_build("job", 17, "eval/a") is None


def test_older_green_builds_do_not_count(fake):
    server = fake({16: ("SUCCESS", "eval/a"), 17: ("FAILURE", "eval/a")})
    assert later_green_build("job", 17, "eval/a") is None
    assert server.fetched == []  # nothing newer to look at


def test_unknown_branch_counts_any_later_green_build(fake):
    fake({17: ("FAILURE", "eval/a"), 18: ("SUCCESS", "eval/b")})
    assert later_green_build("job", 17, None) == 18


def test_scan_is_newest_first_and_capped(fake):
    builds = {n: ("FAILURE", "eval/a") for n in range(18, 18 + jenkins_tool.MAX_BUILDS_TO_SCAN + 10)}
    server = fake(builds)
    assert later_green_build("job", 17, "eval/a") is None
    assert len(server.fetched) == jenkins_tool.MAX_BUILDS_TO_SCAN
    assert server.fetched[0] == max(builds)


@pytest.mark.parametrize("error, message", [
    (jenkins_tool.jenkins.NotFoundException("nope"), "Job 'job' was not found"),
    (jenkins_tool.jenkins.JenkinsException("401"), "Jenkins API error"),
    (RequestsConnectionError("refused"), "Could not reach Jenkins server"),
])
def test_errors_become_jenkins_error(fake, error, message):
    fake({}, error=error)
    with pytest.raises(JenkinsError, match=message):
        later_green_build("job", 17, "eval/a")
