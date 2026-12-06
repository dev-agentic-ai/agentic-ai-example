from typing import Literal, Optional

from pydantic import BaseModel, Field


class LogAnalysis(BaseModel):
    """Output of analyze_logs."""

    category: Literal["code_bug", "test_failure", "dependency", "config", "infra", "flaky"] = Field(
        description="Primary failure category"
    )
    error_summary: str = Field(description="One or two sentences describing the failure")
    key_error_line: str = Field(description="The most relevant error line from the log")
    error_file: Optional[str] = Field(
        default=None,     
        description="File name only, e.g. 'MyTest.java'. No path prefix and no line number. Null if none.",
    )
    confidence: float = Field(
        ge=0, le=1, description="0 to 1. Low if the log is truncated or unclear"
    )


class Correlation(BaseModel):
    """Output of correlate_commits."""

    culprit_sha: Optional[str] = Field(
        default=None, description="SHA of the most likely culprit commit, or null if none fits"
    )
    reasoning: str = Field(description="Why this commit, citing the changed files or lines")
    confidence: float = Field(ge=0, le=1)


class FixProposal(BaseModel):
    """Output of propose_fix."""

    root_cause: str = Field(description="Plain-language root cause")
    suggested_fix: str = Field(description="Concrete, minimal fix steps")
    patch: Optional[str] = Field(default=None, description="Unified diff, only if confident")
    needs_human_review: bool = Field(description="True if the fix is uncertain or risky")


class CorrelateInput(BaseModel):
    """Input payload for correlate_commits."""

    failure: LogAnalysis
    commits: list[dict]


class FixInput(BaseModel):
    """Input payload for propose_fix."""

    failure: LogAnalysis
    culprit_commit: Optional[dict] = None
    correlation_reasoning: str
