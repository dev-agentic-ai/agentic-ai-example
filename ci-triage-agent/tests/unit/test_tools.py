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
