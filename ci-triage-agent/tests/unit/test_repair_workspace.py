"""Tests for repair/workspace.py: the agent's file tools and path rules, on a temp repo."""

import os
from pathlib import Path

import pytest

from ci_triage_agent.repair.schema import EditFile, ListFiles, ReadFile, SearchRepo
from ci_triage_agent.repair.workspace import (
    MAX_LINES_PER_EDIT,
    READ_PAGE_LINES,
    SEARCH_LIMIT,
    ToolUseError,
    Workspace,
    call_tool,
    edit_file,
    list_files,
    read_file,
    search_repo,
)

TEST = "src/test/java/com/acme/StudentControllerTest.java"
MAIN = "src/main/java/com/acme/StudentController.java"
PROPS = "src/main/resources/application.properties"
ASSERTION = '                .andExpect(jsonPath("$.name").value("Birudeo"));'


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    files = {
        "pom.xml": "<project>\n  <artifactId>student-app</artifactId>\n</project>\n",
        MAIN: 'class StudentController {\n    @Value("${test-key}")\n    String key;\n}\n',
        TEST: "class StudentControllerTest {\n    @Test\n    void getById() {\n"
              f"{ASSERTION}\n    }}\n\n    @Test\n    void getAll() {{\n{ASSERTION}\n    }}\n}}\n",
        PROPS: "# test-key=hello\ndb.password=hunter2\n",
        "Jenkinsfile": "pipeline { }\n",
        ".env": "OPENAI_API_KEY=sk-secret\n",
        "target/classes/StudentController.class": "compiled test-key",
        ".git/config": "[core]\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "logo.png").write_bytes(b"\x89PNG\0\0binary test-key")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret outside the sandbox\n")
    os.symlink(outside, root / "link.txt")
    os.symlink(tmp_path, root / "linkdir")
    return root


@pytest.fixture
def ws(repo) -> Workspace:
    return Workspace(repo, allowed_paths=[TEST, MAIN, PROPS, "pom.xml", "Jenkinsfile"])


def read(ws, path, files_read=None, start=1):
    return read_file(ws, ReadFile(path=path, start_line=start), files_read if files_read is not None else set())


# ---------- path rules ----------

@pytest.mark.parametrize("path, message", [
    ("../outside.txt", "outside the repository"),
    ("src/../../outside.txt", "outside the repository"),
    ("/etc/passwd", "repository-relative"),
    ("link.txt", "symlinks"),
    ("linkdir/outside.txt", "symlinks"),
    ("Jenkinsfile", "can't be read or edited"),
    (".env", "can't be read or edited"),
    (".git/config", "can't be read or edited"),
])
def test_path_rules_apply_to_reading(ws, path, message):
    with pytest.raises(ToolUseError, match=message):
        read(ws, path)


def test_blocked_file_stays_blocked_even_if_allowed(ws):
    """Jenkinsfile is in this allowlist on purpose: the block list wins."""
    with pytest.raises(ToolUseError, match="can't be read or edited"):
        edit_file(ws, EditFile(path="Jenkinsfile", old_text="pipeline", new_text="x"), {"Jenkinsfile"})


def test_paths_are_normalised(ws):
    files_read: set[str] = set()
    read(ws, "./src/main/../main/java/com/acme/StudentController.java", files_read)
    assert files_read == {MAIN}


# ---------- list_files ----------

def test_list_files_skips_build_output_vcs_blocked_and_symlinks(ws):
    out = list_files(ws, ListFiles(dir="."), set()).splitlines()
    assert out == ["logo.png", "pom.xml", MAIN, PROPS, TEST]


def test_list_files_on_a_subdirectory_and_errors(ws):
    assert list_files(ws, ListFiles(dir="src/test"), set()) == TEST
    with pytest.raises(ToolUseError, match="not a directory"):
        list_files(ws, ListFiles(dir="pom.xml"), set())


# ---------- read_file ----------

def test_read_file_numbers_lines_and_unlocks_editing(ws):
    files_read: set[str] = set()
    out = read(ws, MAIN, files_read)
    assert out.splitlines()[0] == f"{MAIN} (lines 1-4 of 4)"
    assert out.splitlines()[2] == '   2|     @Value("${test-key}")'
    assert files_read == {MAIN}


def test_read_file_pages_long_files(ws, repo):
    (repo / MAIN).write_text("\n".join(f"line {i}" for i in range(1, 401)))
    first = read(ws, MAIN)
    assert f"(lines 1-{READ_PAGE_LINES} of 400)" in first and f"start_line={READ_PAGE_LINES + 1}" in first
    second = read(ws, MAIN, start=READ_PAGE_LINES + 1)
    assert "(lines 301-400 of 400)" in second and "more:" not in second
    with pytest.raises(ToolUseError, match="past the end"):
        read(ws, MAIN, start=401)


def test_read_file_hides_secrets(ws):
    out = read(ws, PROPS)
    assert "hunter2" not in out and "db.password=[REDACTED]" in out


def test_read_file_refuses_binary_and_missing(ws):
    with pytest.raises(ToolUseError, match="binary"):
        read(ws, "logo.png")
    with pytest.raises(ToolUseError, match="no such file"):
        read(ws, "src/main/java/Nope.java")


# ---------- search_repo ----------

def test_search_finds_usages_and_skips_target_binary_and_blocked(ws):
    out = search_repo(ws, SearchRepo(text="test-key"), set()).splitlines()
    assert out == [f'{MAIN}:2: @Value("${{test-key}}")', f"{PROPS}:1: # test-key=hello"]


def test_search_hides_secrets_and_reports_no_match(ws):
    assert "hunter2" not in search_repo(ws, SearchRepo(text="password"), set())
    assert search_repo(ws, SearchRepo(text="nothing-like-this"), set()) == "No matches for 'nothing-like-this'"


def test_search_is_capped(ws, repo):
    (repo / MAIN).write_text("\n".join("hit" for _ in range(SEARCH_LIMIT + 5)))
    out = search_repo(ws, SearchRepo(text="hit"), set()).splitlines()
    assert len(out) == SEARCH_LIMIT + 1 and out[-1].startswith("... 5 more matches")


# ---------- edit_file ----------

def test_edit_needs_an_allowed_file(ws, repo):
    (repo / "src/main/java/com/acme/Other.java").write_text("class Other {}\n")
    with pytest.raises(ToolUseError, match="not an allowed file"):
        edit_file(ws, EditFile(path="src/main/java/com/acme/Other.java", old_text="Other", new_text="X"),
                  {"src/main/java/com/acme/Other.java"})


def test_edit_needs_a_read_first(ws):
    with pytest.raises(ToolUseError, match="Read .* before editing"):
        edit_file(ws, EditFile(path=MAIN, old_text="String key;", new_text="String key = \"\";"), set())


def test_successful_edit_writes_the_file_and_shows_the_diff(ws, repo):
    files_read: set[str] = set()
    read(ws, PROPS, files_read)
    out = edit_file(ws, EditFile(path=PROPS, old_text="# test-key=hello", new_text="test-key=hello"), files_read)
    assert out.startswith(f"OK: edited {PROPS}")
    assert "-# test-key=hello\n+test-key=hello" in out
    assert (repo / PROPS).read_text().startswith("test-key=hello\n")


def test_edit_must_match_exactly_once(ws):
    files_read: set[str] = set()
    read(ws, TEST, files_read)
    with pytest.raises(ToolUseError, match="matches 2 places"):
        edit_file(ws, EditFile(path=TEST, old_text=ASSERTION, new_text=ASSERTION.replace("Birudeo", "John")),
                  files_read)


@pytest.mark.parametrize("old_text, hint", [
    ('   2|     @Value("${test-key}")', "line-number prefixes"),
    ('@Value("${test-key}")\n  String key;', "whitespace or indentation differs"),
    ("String name;", "copy the text exactly"),
])
def test_not_found_errors_say_what_to_do(ws, old_text, hint):
    files_read: set[str] = set()
    read(ws, MAIN, files_read)
    with pytest.raises(ToolUseError, match=hint):
        edit_file(ws, EditFile(path=MAIN, old_text=old_text, new_text="x"), files_read)


def test_redacted_values_cannot_be_matched_or_written(ws):
    files_read: set[str] = set()
    read(ws, PROPS, files_read)
    with pytest.raises(ToolUseError, match="hidden from you"):
        edit_file(ws, EditFile(path=PROPS, old_text="db.password=[REDACTED]", new_text="db.password=x"), files_read)
    with pytest.raises(ToolUseError, match="Don't write redacted values"):
        edit_file(ws, EditFile(path=PROPS, old_text="# test-key=hello", new_text="key=[REDACTED]"), files_read)


def test_edit_size_is_capped(ws):
    files_read: set[str] = set()
    read(ws, MAIN, files_read)
    big = "\n".join(["// x"] * (MAX_LINES_PER_EDIT + 1))
    with pytest.raises(ToolUseError, match="more than 40 lines"):
        edit_file(ws, EditFile(path=MAIN, old_text="String key;", new_text=big), files_read)


def test_edit_keeps_windows_line_endings(ws, repo):
    (repo / MAIN).write_bytes(b"class A {\r\n    int x = 1;\r\n}\r\n")
    files_read: set[str] = set()
    read(ws, MAIN, files_read)
    edit_file(ws, EditFile(path=MAIN, old_text="int x = 1;", new_text="int x = 2;"), files_read)
    assert (repo / MAIN).read_bytes() == b"class A {\r\n    int x = 2;\r\n}\r\n"


def test_edit_cannot_create_files(repo):
    missing = MAIN.replace("Controller", "Service")
    ws = Workspace(repo, allowed_paths=[missing])          # allowed, but doesn't exist
    with pytest.raises(ToolUseError, match="Only existing files"):
        edit_file(ws, EditFile(path=missing, old_text="a", new_text="b"), {missing})


def test_empty_path_is_rejected_by_the_resolver(ws):
    with pytest.raises(ToolUseError, match="empty"):
        ws.resolve("  ")


# ---------- call_tool: what the graph's tools node uses ----------

def test_call_tool_runs_tools_and_never_raises_for_model_mistakes(ws):
    files_read: set[str] = set()
    assert call_tool(ws, "ReadFile", {"path": MAIN}, files_read).startswith(MAIN)
    assert call_tool(ws, "ReadFile", {"path": "../x"}, files_read).startswith("ERROR: ../x: outside")
    assert call_tool(ws, "ReadFile", {}, files_read).startswith("ERROR: invalid arguments for ReadFile: path")
    assert call_tool(ws, "EditFile", {"path": MAIN, "old_text": "a", "new_text": "a"}, files_read) \
        .startswith("ERROR: invalid arguments for EditFile")
    assert call_tool(ws, "DeleteFile", {"path": MAIN}, files_read).startswith("ERROR: unknown tool 'DeleteFile'")
    assert call_tool(ws, "Submit", {"summary": "x"}, files_read).startswith("ERROR: unknown tool")


def test_files_read_is_shared_across_calls(ws):
    files_read: set[str] = set()
    call_tool(ws, "ReadFile", {"path": MAIN}, files_read)
    out = call_tool(ws, "EditFile", {"path": MAIN, "old_text": "String key;", "new_text": "String key = \"\";"},
                    files_read)
    assert out.startswith("OK: edited")


# ---------- build output folders ----------

def test_a_package_named_build_or_target_is_visible(ws, repo):
    pkg = repo / "src/main/java/com/acme/build/BuildInfo.java"
    pkg.parent.mkdir(parents=True)
    pkg.write_text("class BuildInfo {}\n")
    assert "src/main/java/com/acme/build/BuildInfo.java" in list_files(ws, ListFiles(dir="."), set()).splitlines()


def test_build_output_next_to_a_module_pom_is_skipped(ws, repo):
    (repo / "module-a/target/classes").mkdir(parents=True)
    (repo / "module-a/target/classes/X.class").write_text("x")
    (repo / "module-a/pom.xml").write_text("<project/>\n")
    out = list_files(ws, ListFiles(dir="."), set()).splitlines()
    assert "module-a/pom.xml" in out and not any("target" in p for p in out)


# ---------- macOS: the temp folder is reached through a symlink (/var -> /private/var) ----------

@pytest.fixture
def linked_repo(repo, tmp_path):
    link = tmp_path / "var-link"
    os.symlink(repo.parent, link)          # like /var/folders/... -> /private/var/folders/...
    return link / repo.name


def test_workspace_through_a_symlinked_parent(linked_repo):
    ws = Workspace(linked_repo, allowed_paths=[MAIN])
    listed = [rel for _, rel in ws.iter_files(linked_repo)]          # unresolved start, resolved root
    assert MAIN in listed and listed == [rel for _, rel in ws.iter_files()]
    files_read: set[str] = set()
    read_file(ws, ReadFile(path=MAIN), files_read)
    assert edit_file(ws, EditFile(path=MAIN, old_text="String key;", new_text="String key = \"\";"),
                     files_read).startswith("OK: edited")


def test_symlink_inside_the_repo_is_still_refused_when_the_parent_is_linked(linked_repo):
    ws = Workspace(linked_repo, allowed_paths=[])
    with pytest.raises(ToolUseError, match="symlinks"):
        ws.resolve("link.txt")
