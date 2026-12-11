"""Tests for repair/sandbox.py. Docker is never started: a fake runner stands in."""

import subprocess
from pathlib import Path

import pytest

from ci_triage_agent.config import Settings
from ci_triage_agent.errors import SandboxError
from ci_triage_agent.repair import sandbox as sandbox_mod
from ci_triage_agent.repair.sandbox import DockerSandbox, docker_command, is_infra_failure, maven_script


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(_env_file=None, SANDBOX_ROOT=str(tmp_path / "sb"))


class FakeDocker:
    """Records docker commands and plays back one result, optionally writing surefire XML."""

    def __init__(self, returncode=0, stdout="", reports: dict[str, str] | None = None, raise_exc=None):
        self.returncode, self.stdout, self.reports, self.raise_exc = returncode, stdout, reports or {}, raise_exc
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[:2] == ["docker", "kill"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if self.raise_exc:
            raise self.raise_exc
        reports_dir = Path(cmd[cmd.index("-v", cmd.index("-v") + 1) + 1].split(":")[0])
        for name, xml in self.reports.items():
            (reports_dir / f"TEST-{name}.xml").write_text(xml)
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, "")


def build(fake: FakeDocker, settings: Settings, online=False):
    return DockerSandbox(settings, runner=fake).run_build("/tmp/repo", online=online)


GREEN_XML = '<testsuite tests="4" failures="0" errors="0" skipped="0"/>'
RED_XML = """<testsuite tests="4" failures="1" errors="0" skipped="0">
  <testcase classname="com.acme.StudentControllerTest" name="getById"><failure/></testcase></testsuite>"""


# ---------- the docker command itself ----------

def test_offline_build_has_no_network_and_readonly_source(settings):
    cmd = docker_command(workdir="/tmp/repo", reports_dir="/tmp/r", name="n", online=False,
                         goals=["package"], settings=settings)
    assert cmd[cmd.index("--network") + 1] == "none"
    assert "/tmp/repo:/src:ro" in cmd
    assert f"{settings.sandbox_m2_volume}:/root/.m2" in cmd
    assert "--security-opt" in cmd and "no-new-privileges" in cmd
    assert not {"-e", "--env", "--env-file", "--privileged", "--cap-add"} & set(cmd)


@pytest.mark.parametrize("online", [False, True])
def test_every_build_drops_capabilities_and_has_a_read_only_root(settings, online):
    cmd = docker_command(workdir="/w", reports_dir="/r", name="n", online=online, goals=["package"], settings=settings)
    assert cmd[cmd.index("--cap-drop") + 1] == "ALL"
    assert "--read-only" in cmd
    tmpfs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--tmpfs"]
    assert tmpfs == [f"/work:rw,exec,size={settings.sandbox_work_tmpfs}",
                     f"/tmp:rw,exec,size={settings.sandbox_tmp_tmpfs}"]
    assert cmd.index("--read-only") < cmd.index(settings.sandbox_image)   # docker options, not mvn args


def test_online_build_keeps_network(settings):
    cmd = docker_command(workdir="/w", reports_dir="/r", name="n", online=True, goals=["package"], settings=settings)
    assert "--network" not in cmd


def test_maven_script_builds_a_fresh_copy_and_keeps_exit_code():
    offline = maven_script(["package"], online=False)
    assert offline.startswith("cp -r --preserve=mode,timestamps /src/. /work/ && cd /work")
    assert "cp -a" not in offline   # would need CAP_CHOWN, which the container doesn't have
    assert "mvn -B -ntp -Dstyle.color=never -o package; rc=$?" in offline
    assert offline.endswith("exit $rc")
    assert " -o " not in maven_script(["package"], online=True)


def test_goals_are_shell_quoted():
    assert "'package; rm -rf /'" in maven_script(["package; rm -rf /"], online=False)


# ---------- results ----------

def test_green_build(settings):
    result = build(FakeDocker(0, "[INFO] BUILD SUCCESS", {"a": GREEN_XML}), settings)
    assert result.passed and result.counts.run == 4 and result.error_excerpt == ""


def test_red_build_reads_reports_and_signature(settings):
    out = '[ERROR]   StudentControllerTest.getById:64 JSON path "$.name" expected:<Birudeo> but was:<John>'
    result = build(FakeDocker(1, out, {"a": RED_XML}), settings)
    assert not result.passed and not result.infra_error
    assert result.failing_tests == ["com.acme.StudentControllerTest#getById"]
    assert result.error_signature == "tests:StudentControllerTest#getById"


def test_compile_error_has_no_reports_and_falls_back_to_console(settings):
    out = "[ERROR] /work/src/test/java/A.java:[3,9] cannot find symbol"
    result = build(FakeDocker(1, out), settings)
    assert result.counts.run == 0
    assert result.error_signature == "compile:A.java:cannot find symbol"
    assert "src/test/java/A.java" in result.error_excerpt and "/work/" not in result.error_excerpt


def test_reports_dir_is_removed_after_the_build(settings):
    fake = FakeDocker(0, "", {"a": GREEN_XML})
    build(fake, settings)
    assert list(settings.sandbox_root.glob("ci-triage-reports-*")) == []


# ---------- infra failures don't count against the patch ----------

@pytest.mark.parametrize("code, output", [
    (1, "[ERROR] Cannot access central (https://repo.maven.apache.org/maven2) in offline mode and the artifact "
        "org.apache.maven.surefire:surefire-junit-platform:jar:3.5.6 has not been downloaded from it before."),
    (1, "[ERROR] Could not transfer artifact x:y:pom:1 from/to central: Unknown host repo.maven.apache.org"),
    (125, "docker: Error response from daemon: invalid mount config"),
])
def test_infra_failures_are_flagged(settings, code, output):
    result = build(FakeDocker(code, output), settings)
    assert result.infra_error and not result.passed and result.error_signature == "infra"


def test_green_build_with_scary_warnings_is_still_green():
    assert not is_infra_failure(0, "[WARNING] ... in offline mode ...")


def test_timeout_kills_the_container(settings):
    fake = FakeDocker(raise_exc=subprocess.TimeoutExpired(cmd="docker", timeout=1))
    result = build(fake, settings)
    assert result.infra_error and result.error_signature == "timeout"
    name = fake.calls[0][fake.calls[0].index("--name") + 1]
    assert fake.calls[-1] == ["docker", "kill", name]


def test_missing_docker_is_a_clear_error(settings):
    with pytest.raises(SandboxError, match="docker is not installed"):
        build(FakeDocker(raise_exc=FileNotFoundError("docker")), settings)


def test_secrets_in_build_output_are_redacted(settings):
    out = "[ERROR] Failed with token ghp_" + "a" * 36 + " and password=hunter2"
    result = build(FakeDocker(1, out), settings)
    assert "ghp_" + "a" * 36 not in result.error_excerpt and "hunter2" not in result.error_excerpt


def test_prefetch_runs_online_go_offline(settings):
    fake = FakeDocker(0, "")
    DockerSandbox(settings, runner=fake).prefetch("/tmp/repo")
    script = fake.calls[0][-1]
    assert "--network" not in fake.calls[0] and "dependency:go-offline" in script


def test_commit_author_comes_from_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("REPAIR_GIT_AUTHOR_NAME", "Acme Repair")
    s = Settings(_env_file=None)
    assert s.repair_git_author_name == "Acme Repair"
    assert s.repair_git_author_email == "ci-triage-bot@users.noreply.github.com"


def test_prepare_updates_the_mirror_before_cloning(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(sandbox_mod.gitrepo, "sync_mirror", lambda repo, d, token=None: calls.append(("sync", repo)))
    monkeypatch.setattr(sandbox_mod.gitrepo, "clone", lambda mirror, ref, **kw: calls.append(("clone", ref)) or "/wd")
    s = Settings(_env_file=None, REPO_MIRROR_DIR=str(tmp_path / "m"), SANDBOX_ROOT=str(tmp_path / "sb"))
    assert DockerSandbox(s, runner=FakeDocker()).prepare("acme/app", "main") == "/wd"
    assert calls == [("sync", "acme/app"), ("clone", "main")]       # a new commit is fetched first


def test_a_failed_mirror_update_is_not_fatal(monkeypatch, tmp_path, caplog):
    def offline(*a, **kw):
        raise SandboxError("Could not resolve host: github.com")
    monkeypatch.setattr(sandbox_mod.gitrepo, "sync_mirror", offline)
    monkeypatch.setattr(sandbox_mod.gitrepo, "clone", lambda mirror, ref, **kw: "/wd")
    s = Settings(_env_file=None, REPO_MIRROR_DIR=str(tmp_path / "m"), SANDBOX_ROOT=str(tmp_path / "sb"))
    assert DockerSandbox(s, runner=FakeDocker()).prepare("acme/app", "main") == "/wd"
    assert "Couldn't update the mirror of acme/app" in caplog.text


def test_mirror_update_can_be_turned_off(monkeypatch, tmp_path):
    def must_not_run(*a, **kw):
        raise AssertionError("REPAIR_MIRROR_SYNC=false must not fetch")
    monkeypatch.setattr(sandbox_mod.gitrepo, "sync_mirror", must_not_run)
    monkeypatch.setattr(sandbox_mod.gitrepo, "clone", lambda mirror, ref, **kw: "/wd")
    s = Settings(_env_file=None, REPAIR_MIRROR_SYNC=False, REPO_MIRROR_DIR=str(tmp_path / "m"))
    assert DockerSandbox(s, runner=FakeDocker()).prepare("acme/app", "main") == "/wd"


def test_prepare_clones_from_the_mirror_with_the_configured_author(monkeypatch, tmp_path):
    from repair_fakes import BRANCH, REPO, git, make_student_repo
    mirrors, culprit = make_student_repo(tmp_path)
    monkeypatch.setenv("REPAIR_GIT_AUTHOR_NAME", "Acme Repair")
    s = Settings(_env_file=None, REPO_MIRROR_DIR=str(mirrors), SANDBOX_ROOT=str(tmp_path / "sb"))
    workdir = Path(DockerSandbox(s, runner=FakeDocker()).prepare(REPO, BRANCH))
    assert git(workdir, "rev-parse", "HEAD") == culprit
    assert git(workdir, "config", "user.name") == "Acme Repair"
