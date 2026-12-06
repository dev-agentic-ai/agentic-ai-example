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


@lru_cache
def get_settings() -> Settings:
    return Settings()
