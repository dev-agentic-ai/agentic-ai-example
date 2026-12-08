"""Data models for the Repair Agent.

Two kinds of models live here:

1. Results produced by code (``BuildResult``, ``Attempt``, ``RepairResult``).
   The LLM never fills these in, so they can carry strict consistency rules:
   a result that claims success without evidence fails validation.
2. Tool argument models (``ListFiles`` ... ``Submit``). These are passed to
   ``bind_tools`` and are what the LLM sees as its tools. Their docstrings and
   field descriptions are part of the prompt, so keep them short and exact.
   Fields are flat strings and ints so OpenAI and Gemini treat them the same.

Like ``TriageState``, ``RepairState`` stores these as plain dicts
(``model_dump()``) so checkpoints serialize cleanly; validate them back here.
"""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

RepairStatus = Literal["fixed", "not_fixed", "skipped", "aborted", "error"]

# Every rule the guard can report. A Literal (not free text) so a typo in the
# guard is a validation error, and evals can count violations per rule.
ViolationRule = Literal[
    "path_not_allowed",   # file outside the allowlist, or on the block list
    "diff_too_large",     # too many changed lines or files
    "test_deleted",       # a test file was removed
    "test_disabled",      # @Disabled, @Ignore or assume* added
    "assertion_removed",  # fewer assertions than before in a test file
    "pom_forbidden",      # skip flag, new <plugin> or new <repository> in pom.xml
    "empty_patch",        # submit() with no change
    "secret_added",       # the patch adds a token or a password-like value
]


# --------------------------------------------------------------------------
# Results produced by code
# --------------------------------------------------------------------------
class TestCounts(BaseModel):
    """Totals from the surefire XML reports of one Maven run."""

    __test__ = False  # the name starts with "Test"; stop pytest collecting it

    model_config = ConfigDict(extra="forbid")

    run: int = Field(default=0, ge=0)
    failures: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)

    @property
    def failed(self) -> int:
        """Assertion failures plus errors, the way surefire reports a red test."""
        return self.failures + self.errors


class BuildResult(BaseModel):
    """One Maven run in the sandbox."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    exit_code: int
    counts: TestCounts = Field(default_factory=TestCounts)
    failing_tests: list[str] = Field(default_factory=list, description='"Class#method" entries')
    error_excerpt: str = Field(default="", description="Redacted, trimmed tail of the build output")
    error_signature: str = Field(default="", description="Normalised key error, to spot the same error twice")
    seconds: float = Field(default=0.0, ge=0)
    infra_error: bool = Field(
        default=False,
        description="Timeout, Docker failure or offline-cache miss: not the patch's fault",
    )

    @model_validator(mode="after")
    def _consistent(self) -> "BuildResult":
        if self.passed:
            if self.exit_code != 0:
                raise ValueError("a passed build must have exit_code 0")
            if self.counts.failed or self.failing_tests:
                raise ValueError("a passed build can't have failing tests")
            if self.infra_error:
                raise ValueError("a passed build can't be an infra error")
        return self


class Violation(BaseModel):
    """One guardrail broken by a submitted patch."""

    model_config = ConfigDict(extra="forbid")

    rule: ViolationRule
    detail: str = Field(min_length=1, description="Reason, written so the LLM can act on it")


RelationKind = Literal["restores", "removes", "re_adds", "edits"]


class CulpritRelation(BaseModel):
    """How a fix relates to the culprit commit, for one file. Computed from the two diffs.

    - restores: changes lines back to how they were before the culprit
    - removes:  removes lines the culprit added
    - re_adds:  adds back lines the culprit removed
    - edits:    changes lines the culprit added (not a plain undo)
    """

    model_config = ConfigDict(extra="forbid")

    path: str
    kind: RelationKind
    assertion: bool = False            # the lines involved are test assertions
    lines: int = Field(ge=1)           # how many of the culprit's lines are involved
    sample: Optional[str] = None       # the one line, when it's a single short line


class Attempt(BaseModel):
    """One pass through agent -> guard -> (verify)."""

    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=1)
    diff: str = ""
    summary: str = Field(default="", description="What the LLM said it changed, from submit()")
    tool_calls: int = Field(default=0, ge=0)
    violations: list[Violation] = Field(default_factory=list)
    build: Optional[BuildResult] = Field(default=None, description="None if the guard rejected the patch")

    @model_validator(mode="after")
    def _rejected_patches_are_not_built(self) -> "Attempt":
        if self.violations and self.build is not None:
            raise ValueError("a patch with violations is rolled back, so it can't have a build")
        return self


class RepairResult(BaseModel):
    """The Repair Agent's output: read by the parent graph, the email and the PR body."""

    model_config = ConfigDict(extra="forbid")

    status: RepairStatus
    reason: str = Field(min_length=1, description="One line a reviewer can read, e.g. why it stopped")
    diff: str = ""
    files_changed: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list, description="The edit scope the agent was given")
    base_sha: Optional[str] = Field(default=None, description="Branch head the patch was made against")
    culprit_relations: list[CulpritRelation] = Field(
        default_factory=list, description="How the fix relates to the culprit's changes, per file (fixed runs)")
    baseline: Optional[BuildResult] = Field(default=None, description="Clean checkout, before any patch")
    final_build: Optional[BuildResult] = None
    attempts: list[Attempt] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list, description='PR labels, e.g. "test-expectation-changed"')
    reasoning: str = Field(default="", description="Last submit() summary")
    violations_attempted: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0, description="Model tokens used (input + output)")
    cost_usd: float = Field(default=0.0, ge=0, description="0 unless REPAIR_*_USD_PER_MTOK prices are set")
    seconds: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _fixed_needs_evidence(self) -> "RepairResult":
        """'fixed' is a claim about the build, so it must come with proof.

        This is the schema-level twin of the rule that code, not the model,
        decides success: a RepairResult can't say fixed without a red baseline,
        a green final build and a non-empty diff.
        """
        if self.status != "fixed":
            return self
        if not self.diff.strip() or not self.files_changed:
            raise ValueError("status 'fixed' needs a non-empty diff and files_changed")
        if self.final_build is None or not self.final_build.passed:
            raise ValueError("status 'fixed' needs a passed final_build")
        if self.baseline is None or self.baseline.passed:
            raise ValueError("status 'fixed' needs a failing baseline (the failure must have reproduced)")
        return self


# --------------------------------------------------------------------------
# Tool arguments (what the LLM sees as its tools)
# --------------------------------------------------------------------------
class ListFiles(BaseModel):
    """List files under a directory of the repository (skips target/ and .git/)."""

    dir: str = Field(default=".", description="Repository-relative directory, e.g. src/test/java")


class ReadFile(BaseModel):
    """Read a file with line numbers. You must read a file before editing it."""

    path: str = Field(min_length=1, description="Repository-relative file path")
    start_line: int = Field(default=1, ge=1, description="First line to show; long files come in pages")


class SearchRepo(BaseModel):
    """Find a literal text in the repository. Returns file:line and a short excerpt."""

    text: str = Field(min_length=2, description="Exact text to look for, e.g. a symbol or property key")


class EditFile(BaseModel):
    """Replace exactly one occurrence of old_text with new_text in an allowed file."""

    path: str = Field(min_length=1, description="Repository-relative file path")
    old_text: str = Field(
        min_length=1,
        description="Text copied exactly from the file, including indentation but without the "
        "line-number prefix read_file shows. Must match exactly once.",
    )
    new_text: str = Field(description="Replacement text")

    @model_validator(mode="after")
    def _changes_something(self) -> "EditFile":
        if self.old_text == self.new_text:
            raise ValueError("old_text and new_text are the same; the edit would change nothing")
        return self


class Submit(BaseModel):
    """Finish this attempt. Code then checks and builds your change."""

    summary: str = Field(min_length=1, description="What you changed and why, in one or two sentences")


# Order is the order the tools are shown to the model.
TOOL_ARG_MODELS: tuple[type[BaseModel], ...] = (ListFiles, ReadFile, SearchRepo, EditFile, Submit)
