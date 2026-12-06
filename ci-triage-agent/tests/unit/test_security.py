import pytest

from ci_triage_agent.agent.security import REDACTED, redact_secrets


@pytest.mark.parametrize(
    "text, secret",
    [
        ("password=hunter2", "hunter2"),
        ("DB_PASSWORD: s3cr3t!", "s3cr3t!"),
        ('api_key="abc123def456"', "abc123def456"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"),
        ("export AWS_KEY=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("token ghp_" + "a" * 36, "ghp_" + "a" * 36),
        ("OPENAI sk-" + "b" * 30, "sk-" + "b" * 30),
        ("git clone https://user:p4ssw0rd@github.com/acme/shop.git", "p4ssw0rd"),
    ],
)
def test_secret_is_removed(text, secret):
    result = redact_secrets(text)
    assert secret not in result
    assert REDACTED in result


def test_private_key_block_is_removed():
    text = "before\n-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\ndef\n-----END RSA PRIVATE KEY-----\nafter"
    result = redact_secrets(text)
    assert "MIIEabc" not in result
    assert "before" in result and "after" in result


def test_key_name_is_kept_for_context():
    assert redact_secrets("db.password=hunter2").startswith("db.password=")


def test_normal_log_lines_are_untouched():
    line = "[ERROR] Tests run: 12, Failures: 1 at OrderService.java:42 Caused by: NullPointerException"
    assert redact_secrets(line) == line


def test_empty_input():
    assert redact_secrets("") == ""
