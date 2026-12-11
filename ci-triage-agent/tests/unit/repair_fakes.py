"""Shared fakes for the repair loop tests (not a test module).

- ``make_student_repo``: a tiny Spring-like repo whose culprit commit breaks a
  test assertion, like build_17 (John -> Birudeo).
- ``FakeSandbox``: real git on that repo (clone, checkpoint, rollback, diff are
  the real functions); only Maven is scripted. A build can be a function of the
  files, e.g. "passes when the test expects John again".
- ``ScriptedLLM``: plays back AIMessages, records what it was sent.
"""

import subprocess
import uuid
from pathlib import Path
from typing import Callable, Iterable, Optional, Union

from langchain_core.messages import AIMessage

from ci_triage_agent.repair import gitrepo
from ci_triage_agent.repair.schema import BuildResult, TestCounts

REPO = "acme/student-app"
BRANCH = "eval/test-01"
TEST = "src/test/java/com/acme/StudentControllerTest.java"
MAIN = "src/main/java/com/acme/StudentController.java"
SIG = "tests:StudentControllerTest#getById"
GOOD_LINE = '        .andExpect(jsonPath("$.name").value("John"));'
BAD_LINE = '        .andExpect(jsonPath("$.name").value("Birudeo"));'

RED = BuildResult(passed=False, exit_code=1, counts=TestCounts(run=4, failures=1),
                  failing_tests=["com.acme.StudentControllerTest#getById"], error_signature=SIG,
                  error_excerpt='[ERROR]   StudentControllerTest.getById:9 expected:<Birudeo> but was:<John>')
GREEN = BuildResult(passed=True, exit_code=0, counts=TestCounts(run=4))
INFRA = BuildResult(passed=False, exit_code=1, infra_error=True, error_signature="infra",
                    error_excerpt="[ERROR] Cannot access central in offline mode")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_student_repo(root: Path) -> tuple[Path, str]:
    """Upstream repo + mirror. Returns (mirror_dir, culprit_sha)."""
    up = root / "upstream"
    (up / "src/main/java/com/acme").mkdir(parents=True)
    (up / "src/test/java/com/acme").mkdir(parents=True)
    git(up, "init", "-q", "-b", "main")
    git(up, "config", "user.email", "dev@test")
    git(up, "config", "user.name", "dev")
    (up / "pom.xml").write_text("<project>\n  <dependencies>\n  </dependencies>\n</project>\n")
    (up / "Jenkinsfile").write_text("pipeline { }\n")
    (up / MAIN).write_text('class StudentController {\n    String name() { return "John"; }\n}\n')
    (up / TEST).write_text("class StudentControllerTest {\n    @Test\n    void getById() {\n"
                           f"        mockMvc.perform(get(\"/student/1\"))\n{GOOD_LINE}\n    }}\n}}\n")
    git(up, "add", "-A")
    git(up, "commit", "-qm", "base")
    git(up, "checkout", "-qb", BRANCH)
    (up / TEST).write_text((up / TEST).read_text().replace(GOOD_LINE, BAD_LINE))
    git(up, "commit", "-qam", "change expected name")
    culprit = git(up, "rev-parse", "HEAD")
    mirrors = root / "mirrors"
    gitrepo.sync_mirror(REPO, mirrors, url=str(up))
    return mirrors, culprit


Builder = Callable[[Path, bool], BuildResult]


def expects_john(workdir: Path, online: bool) -> BuildResult:
    """Green exactly when the test expects John again (and still has its assertion)."""
    text = (workdir / TEST).read_text()
    return GREEN if GOOD_LINE in text else RED


class FakeSandbox:
    """Real git, scripted Maven. ``builds``: BuildResults in order, or one function of the files."""

    def __init__(self, mirror_dir: Path, root: Path, builds: Union[Builder, Iterable[BuildResult], None] = None,
                 prefetch: Optional[BuildResult] = None, prepare_error: Optional[Exception] = None):
        self.mirror_dir, self.root = mirror_dir, root
        self.builder = builds if callable(builds) else None
        self.queue = [] if callable(builds) or builds is None else list(builds)
        self.prefetch_result = prefetch or BuildResult(passed=True, exit_code=0)
        self.prepare_error = prepare_error
        self.calls: list[tuple] = []
        self.cleaned: list[str] = []

    # git side: the real functions
    def prepare(self, repo, ref):
        self.calls.append(("prepare", ref))
        if self.prepare_error:
            raise self.prepare_error
        return str(gitrepo.clone(gitrepo.mirror_path(repo, self.mirror_dir), ref, root=self.root))

    def head(self, workdir):
        return gitrepo.head(Path(workdir))

    def checkpoint(self, workdir, message):
        return gitrepo.checkpoint(Path(workdir), message)

    def rollback(self, workdir, to_sha):
        self.calls.append(("rollback", to_sha))
        gitrepo.rollback(Path(workdir), to_sha)

    def diff(self, workdir, base_sha):
        return gitrepo.diff(Path(workdir), base_sha)

    def changed_files(self, workdir, base_sha):
        return gitrepo.changed_files(Path(workdir), base_sha)

    def commit_diff(self, workdir, sha):
        return gitrepo.commit_diff(Path(workdir), sha)

    def commit_files(self, workdir, sha):
        return gitrepo.commit_files(Path(workdir), sha)

    def cleanup(self, workdir):
        self.cleaned.append(workdir)
        gitrepo.remove(Path(workdir))

    # Maven side: scripted
    def run_build(self, workdir, online):
        self.calls.append(("build", Path(workdir).name, online))
        if self.builder:
            return self.builder(Path(workdir), online)
        if not self.queue:
            raise AssertionError("FakeSandbox: no scripted build left")
        return self.queue.pop(0)

    def prefetch(self, workdir):
        self.calls.append(("prefetch", Path(workdir).name))
        return self.prefetch_result


def call(name: str, **args) -> dict:
    return {"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}"}


def ai(*calls: dict, tokens_in: int = 1000, tokens_out: int = 100) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls),
                     usage_metadata={"input_tokens": tokens_in, "output_tokens": tokens_out,
                                     "total_tokens": tokens_in + tokens_out})


class ScriptedLLM:
    """Plays back replies in order. A reply may be an Exception to raise."""

    def __init__(self, replies: Iterable[Union[AIMessage, Exception]]):
        self.replies = list(replies)
        self.received: list[list] = []

    def invoke(self, messages):
        self.received.append(list(messages))
        if not self.replies:
            raise AssertionError("ScriptedLLM: no reply left")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def fix_turns(path: str = TEST, old: str = BAD_LINE, new: str = GOOD_LINE, summary: str = "revert the name"):
    """The three model turns of a typical attempt: read, edit, submit."""
    return [ai(call("ReadFile", path=path)),
            ai(call("EditFile", path=path, old_text=old, new_text=new)),
            ai(call("Submit", summary=summary))]
