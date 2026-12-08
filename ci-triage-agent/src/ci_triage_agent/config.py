"""Application settings.

Settings are loaded lazily through ``get_settings()`` so that importing the
package (for tests, ``langgraph dev`` or graph drawing) never requires real
credentials.
"""

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- LLM providers: only the providers you actually use need a key ---
    openai_api_key: Optional[str] = Field(default=None, alias="OPENAI_API_KEY")
    gemini_api_key: Optional[str] = Field(default=None, alias="GEMINI_API_KEY")
    anthropic_api_key: Optional[str] = Field(default=None, alias="ANTHROPIC_API_KEY")

    # --- One model per LLM node, written as "provider:model" ---
    # Providers: openai, google_genai, anthropic (see langchain init_chat_model).
    analyze_model: str = Field(default="openai:gpt-6-luna", alias="ANALYZE_MODEL")
    correlate_model: str = Field(default="openai:gpt-6.1-terra", alias="CORRELATE_MODEL")
    fix_model: str = Field(default="openai:gpt-6.2-sol", alias="FIX_MODEL")

    # --- Jenkins ---
    jenkins_url: str = Field(..., alias="JENKINS_URL")
    jenkins_user: str = Field(..., alias="JENKINS_USER")
    jenkins_api_token: str = Field(..., alias="JENKINS_API_TOKEN")
    jenkins_timeout: int = Field(default=15, alias="JENKINS_TIMEOUT")

    # --- GitHub ---
    github_token: str = Field(..., alias="GITHUB_TOKEN")
    github_default_repo: str = Field(default="", alias="GITHUB_DEFAULT_REPO")

    # --- SMTP email ---
    smtp_host: str = Field(..., alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(..., alias="SMTP_USER")
    smtp_password: str = Field(..., alias="SMTP_PASSWORD")
    alert_recipient: str = Field(..., alias="ALERT_RECIPIENT")

    # --- Repair Agent (see docs: repair-agent-plan.md) ---
    # False hides "Attempt repair" from the reviewer, e.g. on a machine without Docker.
    repair_enabled: bool = Field(default=True, alias="REPAIR_ENABLED")
    # Needs a model with reliable tool calling. Compare models with the repair evals.
    repair_model: str = Field(default="openai:gpt-6.2-sol", alias="REPAIR_MODEL")
    repair_max_attempts: int = Field(default=3, ge=1, le=5, alias="REPAIR_MAX_ATTEMPTS")
    repair_max_tool_calls: int = Field(default=15, ge=1, alias="REPAIR_MAX_TOOL_CALLS")  # per attempt
    repair_max_diff_lines: int = Field(default=80, ge=1, alias="REPAIR_MAX_DIFF_LINES")
    repair_max_files: int = Field(default=3, ge=1, alias="REPAIR_MAX_FILES")
    repair_min_confidence: float = Field(default=0.7, ge=0, le=1, alias="REPAIR_MIN_CONFIDENCE")
    # Provisional: reset to ~2-3x the median cost of a successful run once measured.
    repair_cost_cap_usd: float = Field(default=0.50, gt=0, alias="REPAIR_COST_CAP_USD")
    repair_wall_clock_s: int = Field(default=900, ge=60, alias="REPAIR_WALL_CLOCK_S")
    # Token budget per repair run: works for any model, even without prices.
    repair_max_tokens: int = Field(default=300_000, ge=1_000, alias="REPAIR_MAX_TOKENS")
    # USD per million tokens for REPAIR_MODEL. 0 = unknown: cost isn't tracked, the token budget still applies.
    repair_input_usd_per_mtok: float = Field(default=0.0, ge=0, alias="REPAIR_INPUT_USD_PER_MTOK")
    repair_output_usd_per_mtok: float = Field(default=0.0, ge=0, alias="REPAIR_OUTPUT_USD_PER_MTOK")
    # Author of the repair commits (they appear in the draft PR).
    repair_git_author_name: str = Field(default="ci-triage-bot", min_length=1, alias="REPAIR_GIT_AUTHOR_NAME")
    repair_git_author_email: str = Field(default="ci-triage-bot@users.noreply.github.com", min_length=3,
                                         alias="REPAIR_GIT_AUTHOR_EMAIL")

    # --- Repair sandbox (Docker) ---
    sandbox_image: str = Field(default="maven:3.9-eclipse-temurin-21", alias="SANDBOX_IMAGE")  # match the pom's JDK
    sandbox_build_timeout_s: int = Field(default=600, ge=30, alias="SANDBOX_BUILD_TIMEOUT_S")
    sandbox_memory: str = Field(default="2g", alias="SANDBOX_MEMORY")
    sandbox_cpus: str = Field(default="2", alias="SANDBOX_CPUS")
    sandbox_m2_volume: str = Field(default="ci-triage-m2", alias="SANDBOX_M2_VOLUME")
    # Maven goals for every sandbox build. Jenkins runs "clean package"; each sandbox
    # build starts from a fresh copy of the source, so "clean" isn't needed.
    sandbox_maven_goals: str = Field(default="package", alias="SANDBOX_MAVEN_GOALS")
    # Where temp clones go. Default: the system temp dir. Must be a folder Docker can mount.
    sandbox_root: Optional[Path] = Field(default=None, alias="SANDBOX_ROOT")
    repo_mirror_dir: Path = Field(default=PROJECT_ROOT / ".mirrors", alias="REPO_MIRROR_DIR")

    # --- GitHub draft PRs: a separate, write-scoped token for one repo ---
    # Optional: without it, repair still runs but no PR is opened.
    github_pr_token: Optional[str] = Field(default=None, alias="GITHUB_PR_TOKEN")


@lru_cache
def get_settings() -> Settings:
    return Settings()
