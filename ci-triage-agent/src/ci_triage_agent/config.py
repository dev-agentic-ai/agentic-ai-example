from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Gemini
    gemini_api_key: str = Field(..., alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")

    # Jenkins
    jenkins_url: str = Field(..., alias="JENKINS_URL")
    jenkins_user: str = Field(..., alias="JENKINS_USER")
    jenkins_api_token: str = Field(..., alias="JENKINS_API_TOKEN")
    jenkins_timeout: int = Field(default=15, alias="JENKINS_TIMEOUT")

    # GitHub
    github_token: str = Field(..., alias="GITHUB_TOKEN")
    github_default_repo: str = Field(default="", alias="GITHUB_DEFAULT_REPO")

    # SMTP Email
    smtp_host: str = Field(..., alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(..., alias="SMTP_USER")
    smtp_password: str = Field(..., alias="SMTP_PASSWORD")
    alert_recipient: str = Field(..., alias="ALERT_RECIPIENT")


settings = Settings()