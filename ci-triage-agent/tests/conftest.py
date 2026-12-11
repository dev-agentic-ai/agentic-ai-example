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

# Don't read the developer's .env in tests: a real token or a changed limit
# (e.g. GITHUB_PR_TOKEN, REPAIR_ENABLED=false) must not change test results.
# Tests that need a value set it with monkeypatch.setenv. Live evals
# (RUN_EVALS=1, tests/evals) do need the real API keys and models from .env.
if os.environ.get("RUN_EVALS") != "1":
    from ci_triage_agent.config import Settings

    Settings.model_config["env_file"] = None


@pytest.fixture(autouse=True)
def _fresh_settings():
    from ci_triage_agent.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
