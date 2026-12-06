"""Schema and loader for eval cases.

Each case lives in ``evals/cases/<case_id>/`` with:

    build.log       raw Jenkins console output (fixture)
    commits.json    commit window with diffs (fixture)
    meta.json       build URL, result, SHA (optional)
    expected.yaml   ground-truth labels, validated by ``ExpectedResult``

See ``evals/LABELING.md`` for how labels are chosen.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

# Fine-grained classes used for labelling (see LABELING.md).
FailureClass = Literal[
    "compile_error",
    "test_failure",
    "dependency",
    "spring_context",
    "db_migration",
    "static_analysis",
    "oom",
    "network",
    "flaky",
    "pipeline",
]

# Coarse categories produced by analyze_logs (LogAnalysis.category).
Category = Literal["code_bug", "test_failure", "dependency", "config", "infra", "flaky"]

CLASS_TO_CATEGORY: dict[str, Category] = {
    "compile_error": "code_bug",
    "test_failure": "test_failure",
    "dependency": "dependency",
    "spring_context": "config",
    "db_migration": "code_bug",
    "static_analysis": "code_bug",
    "oom": "infra",  # overridden to code_bug when a commit caused it (see expected_category)
    "network": "infra",
    "flaky": "flaky",
    "pipeline": "infra",
}

SHA_PATTERN = r"^[0-9a-f]{7,40}$"


class ExpectedResult(BaseModel):
    """Ground truth for one eval case (expected.yaml)."""

    model_config = ConfigDict(extra="forbid")  # a typo'd field name is an error, not ignored

    failure_class: FailureClass
    key_error_contains: list[str] = Field(
        min_length=1,
        description="Exact substring(s) of build.log. A string or a list; the model's key error "
        "line counts as correct if it contains any one of them.",
    )
    culprit_sha: Optional[str] = Field(default=None, pattern=SHA_PATTERN)
    fix_sha: Optional[str] = Field(default=None, pattern=SHA_PATTERN)
    fix_files: list[str] = Field(default_factory=list)
    should_abstain: bool
    reviewed: bool = False
    notes: str = ""

    @field_validator("key_error_contains", mode="before")
    @classmethod
    def _key_errors_as_list(cls, v):
        return [v] if isinstance(v, str) else v

    @field_validator("key_error_contains")
    @classmethod
    def _key_errors_not_trivial(cls, v: list[str]) -> list[str]:
        short = [k for k in v if len(k.strip()) < 3]
        if short:
            raise ValueError(f"each key error must be at least 3 characters: {short}")
        return v

    def key_error_matches(self, line: Optional[str]) -> bool:
        """True if the model's key error line contains any accepted substring
        (case and whitespace are ignored)."""
        got = " ".join((line or "").lower().split())
        return any(" ".join(k.lower().split()) in got for k in self.key_error_contains)

    @field_validator("culprit_sha", "fix_sha", mode="before")
    @classmethod
    def _sha_must_be_text(cls, v):
        # YAML reads an all-digit SHA like 1877329 as an int, and 0123456 as octal.
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            raise ValueError(f'SHA was read as a number ({v}); put it in quotes, e.g. "{v}"')
        return v.lower() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _consistent(self) -> "ExpectedResult":
        if self.should_abstain and self.culprit_sha:
            raise ValueError("should_abstain is true, so culprit_sha must be null")
        if not self.should_abstain and not self.culprit_sha:
            raise ValueError("culprit_sha is required unless should_abstain is true")
        if self.fix_sha and not self.fix_files:
            raise ValueError("fix_sha is set, so list the fix_files it changed")
        if self.fix_files and not self.fix_sha:
            raise ValueError("fix_files is set, so fix_sha is required")
        if self.fix_sha and self.culprit_sha and self.fix_sha == self.culprit_sha:
            raise ValueError("fix_sha and culprit_sha can't be the same commit")
        return self

    @property
    def expected_category(self) -> Category:
        """The LogAnalysis.category the pipeline should output for this case."""
        if self.failure_class == "oom" and not self.should_abstain:
            return "code_bug"
        return CLASS_TO_CATEGORY[self.failure_class]

    @property
    def fix_file_names(self) -> set[str]:
        """File names only, comparable with LogAnalysis.error_file."""
        return {Path(f).name for f in self.fix_files}

    def culprit_matches(self, sha: Optional[str]) -> bool:
        """True if a predicted SHA (short or full) is the labelled culprit."""
        if self.culprit_sha is None or sha is None:
            return self.culprit_sha is None and sha is None
        sha = sha.lower()
        return sha.startswith(self.culprit_sha) or self.culprit_sha.startswith(sha)


class EvalCase(BaseModel):
    """One loaded case: labels plus the fixtures the pipeline will see."""

    case_id: str
    path: Path
    expected: ExpectedResult
    log: str
    commits: list[dict]
    meta: dict = Field(default_factory=dict)


class CaseError(Exception):
    """A case failed validation. ``problems`` lists every issue found."""

    def __init__(self, case_id: str, problems: list[str]):
        self.case_id, self.problems = case_id, problems
        super().__init__(f"{case_id}: " + "; ".join(problems))


def load_case(case_dir: str | Path) -> EvalCase:
    """Load one case and check its labels against its own fixtures."""
    case_dir = Path(case_dir)
    case_id = case_dir.name
    problems: list[str] = []

    for name in ("expected.yaml", "build.log", "commits.json"):
        if not (case_dir / name).is_file():
            problems.append(f"missing {name}")
    if problems:
        raise CaseError(case_id, problems)

    raw = yaml.safe_load((case_dir / "expected.yaml").read_text(encoding="utf-8")) or {}
    try:
        expected = ExpectedResult.model_validate(raw)
    except ValidationError as e:
        raise CaseError(case_id, [_fmt(err) for err in e.errors()]) from None

    log = (case_dir / "build.log").read_text(encoding="utf-8", errors="replace")
    commits = json.loads((case_dir / "commits.json").read_text(encoding="utf-8"))
    meta_path = case_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}

    # Cross-checks: labels must point at things that exist in this case's fixtures.
    for key in expected.key_error_contains:
        if key not in log:
            problems.append(f"key_error_contains not found in build.log: {key!r}")
    if expected.culprit_sha and not any(c.get("sha", "").startswith(expected.culprit_sha) for c in commits):
        problems.append(f"culprit_sha {expected.culprit_sha} is not in commits.json")
    if problems:
        raise CaseError(case_id, problems)

    return EvalCase(case_id=case_id, path=case_dir, expected=expected, log=log, commits=commits, meta=meta)


def load_cases(root: str | Path, reviewed_only: bool = False) -> list[EvalCase]:
    """Load every case under ``root``. Raises CaseError on the first invalid case."""
    cases = [load_case(d) for d in sorted(Path(root).iterdir()) if d.is_dir() and not d.name.startswith(".")]
    return [c for c in cases if c.expected.reviewed] if reviewed_only else cases


def _fmt(err: dict) -> str:
    loc = ".".join(str(p) for p in err.get("loc", ())) or "expected.yaml"
    msg = err.get("msg", "").removeprefix("Value error, ")
    return f"{loc}: {msg}"
