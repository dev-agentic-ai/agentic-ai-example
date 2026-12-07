import smtplib

import pytest

from ci_triage_agent.errors import EmailError
from ci_triage_agent.tools import email_tool
from ci_triage_agent.tools.jenkins_tool import _truncate_log


# ---- jenkins log truncation ------------------------------------------------
def test_short_log_is_not_truncated():
    text, truncated = _truncate_log("a\nb\nc", max_lines=200)
    assert truncated is False
    assert text.startswith("[Full log: 3 lines]")


def test_long_log_keeps_the_tail():
    raw = "\n".join(f"line {i}" for i in range(500))
    text, truncated = _truncate_log(raw, max_lines=50)
    assert truncated is True
    assert "line 499" in text
    assert "line 0\n" not in text
    assert "showing last 50 of 500" in text


def test_char_budget_also_truncates():
    raw = "\n".join("x" * 500 for _ in range(100))
    text, truncated = _truncate_log(raw, max_lines=100)
    assert truncated is True
    assert "chars of 100 total lines" in text


def test_empty_log():
    assert _truncate_log("", max_lines=200) == ("[No console output returned]", False)


# ---- email -----------------------------------------------------------------
class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.sent = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        self.sent.append(msg)


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def test_email_uses_default_recipient(fake_smtp):
    to = email_tool.send_rca_email("Subject", "Body")
    assert to == "oncall@test"
    msg = fake_smtp.instances[0].sent[0]
    assert msg["Subject"] == "Subject"
    assert msg["To"] == "oncall@test"


def test_email_recipient_override(fake_smtp):
    assert email_tool.send_rca_email("S", "B", recipient="me@test") == "me@test"


def test_email_failure_raises(monkeypatch):
    class Boom(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(smtplib, "SMTP", Boom)
    with pytest.raises(EmailError, match="authentication failed"):
        email_tool.send_rca_email("S", "B")


# ---- built commit SHA from Jenkins -----------------------------------------
from types import SimpleNamespace

from ci_triage_agent.tools import github_tool, jenkins_tool
from ci_triage_agent.tools.jenkins_tool import _built_sha

BUILT = "1877329" + "0" * 33


def test_built_sha_read_from_git_build_data():
    info = {"actions": [{}, None, {"_class": "hudson.model.CauseAction"},
                        {"_class": "hudson.plugins.git.util.BuildData",
                         "lastBuiltRevision": {"SHA1": BUILT}}]}
    assert _built_sha(info) == BUILT


def test_built_sha_takes_the_first_checkout():
    info = {"actions": [{"lastBuiltRevision": {"SHA1": BUILT}},
                        {"lastBuiltRevision": {"SHA1": "f" * 40}}]}  # e.g. a shared library
    assert _built_sha(info) == BUILT


@pytest.mark.parametrize("info", [{}, {"actions": []}, {"actions": [{"lastBuiltRevision": None}]}])
def test_built_sha_missing(info):
    assert _built_sha(info) is None


def test_get_jenkins_logs_returns_built_sha(monkeypatch):
    class FakeServer:
        def __init__(self, *a, **k):
            pass

        def get_build_info(self, job, number):
            return {"result": "FAILURE", "url": "http://j/16/",
                    "actions": [{"lastBuiltRevision": {"SHA1": BUILT}}]}

        def get_build_console_output(self, job, number):
            return "[ERROR] boom"

    monkeypatch.setattr(jenkins_tool.jenkins, "Jenkins", FakeServer)
    build = jenkins_tool.get_jenkins_logs("job", 16)
    assert build.commit_sha == BUILT and build.status == "FAILURE"


# ---- GitHub window start ---------------------------------------------------
class FakeRepo:
    def __init__(self):
        self.refs = []

    def get_commits(self, sha=None):
        self.refs.append(sha)
        return []


@pytest.fixture
def fake_repo(monkeypatch):
    repo = FakeRepo()
    gh = SimpleNamespace(get_repo=lambda name: repo)
    monkeypatch.setattr(github_tool, "Github", lambda **kw: gh)
    monkeypatch.setattr(github_tool.Auth, "Token", lambda token: token, raising=False)
    return repo


def test_commits_start_at_sha(fake_repo):
    github_tool.get_latest_commits("acme/shop", sha=BUILT)
    assert fake_repo.refs == [BUILT]


def test_sha_takes_precedence_over_branch(fake_repo):
    github_tool.get_latest_commits("acme/shop", branch="main", sha=BUILT)
    assert fake_repo.refs == [BUILT]


def test_no_sha_or_branch_uses_default_branch_head(fake_repo):
    github_tool.get_latest_commits("acme/shop")
    assert fake_repo.refs == [None]
