"""Test isolation: dummy credentials so tests never touch real services.

These assignments run before any ``get_settings()`` call. Environment
variables take priority over ``.env``, so a developer's real keys are never used.
"""

import os

import pytest

_DUMMY_ENV = {
    "JENKINS_URL": "http://jenkins.test",
    "JENKINS_USER": "tester",
    "JENKINS_API_TOKEN": "dummy-token",
    "GITHUB_TOKEN": "dummy-token",
    "GITHUB_DEFAULT_REPO": "acme/shop",
    "SMTP_HOST": "smtp.test",
    "SMTP_PORT": "587",
    "SMTP_USER": "bot@test",
    "SMTP_PASSWORD": "dummy-password",
    "ALERT_RECIPIENT": "oncall@test",
}
os.environ.update(_DUMMY_ENV)


@pytest.fixture(autouse=True)
def _fresh_settings():
    from ci_triage_agent.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
