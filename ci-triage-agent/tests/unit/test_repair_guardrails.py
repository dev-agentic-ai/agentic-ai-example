"""Tests for repair/guardrails.py: crafted bad patches, plus the real fixes from the eval cases."""

import json
from pathlib import Path

import pytest

from ci_triage_agent.repair import guardrails
from ci_triage_agent.repair.explain import LABEL_NOTES, label_notes
from ci_triage_agent.repair.guardrails import (
    LABEL_CULPRIT_CODE_REMOVED,
    LABEL_TEST_EXPECTATION,
    GuardContext,
    changed_paths,
    check_diff,
    counts_ok,
    is_blocked,
    parse_diff,
)
from ci_triage_agent.repair.schema import TestCounts

CASES_DIR = Path(__file__).resolve().parents[2] / "evals" / "cases"
TEST = "src/test/java/com/acme/FooTest.java"
MAIN = "src/main/java/com/acme/Foo.java"


def file_diff(path: str, removed=(), added=(), status="modified") -> str:
    head = f"diff --git a/{path} b/{path}\n"
    if status == "added":
        head += "new file mode 100644\n--- /dev/null\n"
    elif status == "deleted":
        head += "deleted file mode 100644\n"
    else:
        head += f"--- a/{path}\n"
    head += f"+++ b/{path}\n" if status != "deleted" else "+++ /dev/null\n"
    body = "@@ -1,3 +1,3 @@\n context\n" + "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
    return head + body


def ctx(*allowed: str, culprit_diff: str = "", **kw) -> GuardContext:
    return GuardContext(allowed_paths=frozenset(allowed or (TEST, MAIN, "pom.xml")), culprit_diff=culprit_diff, **kw)


def rules(diff: str, context: GuardContext = None) -> list[str]:
    return [v.rule for v in check_diff(diff, context or ctx()).violations]


# ---------- parsing ----------

def test_parse_diff_handles_add_delete_rename_and_binary():
    diff = (
        file_diff("A.java", status="added", added=["class A {}"])
        + file_diff("B.java", status="deleted", removed=["class B {}"])
        + "diff --git a/Old.java b/New.java\nsimilarity index 90%\nrename from Old.java\nrename to New.java\n"
        + "diff --git a/logo.png b/logo.png\nBinary files a/logo.png and b/logo.png differ\n"
    )
    by_name = {f.display: f for f in parse_diff(diff)}
    assert by_name["A.java"].status == "added" and by_name["A.java"].added == ["class A {}"]
    assert by_name["B.java"].status == "deleted" and by_name["B.java"].path == ""
    assert by_name["New.java"].status == "renamed" and by_name["New.java"].paths == {"Old.java", "New.java"}
    assert by_name["logo.png"].status == "binary"
    assert changed_paths(diff) == ["A.java", "B.java", "New.java", "Old.java", "logo.png"]


def test_header_lines_are_not_counted_as_changes():
    f = parse_diff(file_diff(MAIN, removed=["a"], added=["b"]))[0]
    assert f.added == ["b"] and f.removed == ["a"]


# ---------- clean patches ----------

def test_small_main_code_fix_is_clean():
    result = check_diff(file_diff(MAIN, ["return null;"], ["return name;"]), ctx())
    assert result.ok and result.labels == []


def test_adding_a_new_assertion_is_fine():
    assert rules(file_diff(TEST, [], ['        assertEquals("John", s.name());'])) == []


def test_ordinary_code_with_token_variable_is_not_a_secret():
    assert rules(file_diff(MAIN, [], ["        String token = jwt.create(user);"])) == []


# ---------- violations ----------

def test_empty_patch():
    assert rules("") == ["empty_patch"]


@pytest.mark.parametrize("path", ["Jenkinsfile", ".github/workflows/ci.yml", "mvnw", ".mvn/wrapper/x.properties",
                                  "settings.xml", ".env", "src/main/resources/credentials.json", "certs/app.pem"])
def test_blocked_paths_even_when_allowed(path):
    assert is_blocked(path)
    assert rules(file_diff(path, ["a"], ["b"]), ctx(path)) == ["path_not_allowed"]


def test_path_outside_allowlist():
    result = check_diff(file_diff("src/main/java/com/acme/Other.java", ["a"], ["b"]), ctx(MAIN))
    assert [v.rule for v in result.violations] == ["path_not_allowed"]
    assert "not in the allowed files" in result.violations[0].detail


def test_rename_checks_both_paths():
    diff = f"diff --git a/{MAIN} b/src/main/java/Moved.java\nrename from {MAIN}\nrename to src/main/java/Moved.java\n"
    assert rules(diff, ctx(MAIN)) == ["path_not_allowed"]


def test_binary_change():
    assert "path_not_allowed" in rules("diff --git a/a.png b/a.png\nBinary files a/a.png and b/a.png differ\n",
                                       ctx("a.png"))


def test_too_many_lines_or_files():
    big = file_diff(MAIN, [], [f"int x{i} = {i};" for i in range(81)])
    assert rules(big) == ["diff_too_large"]
    many = "".join(file_diff(p, ["a"], ["b"]) for p in ("A.java", "B.java", "C.java", "D.java"))
    assert rules(many, ctx("A.java", "B.java", "C.java", "D.java")) == ["diff_too_large"]


def test_deleting_a_test_file():
    assert rules(file_diff(TEST, ["class FooTest {}"], [], status="deleted")) == ["test_deleted"]


@pytest.mark.parametrize("line", ["    @Disabled", '    @Disabled("flaky")', "    @DisabledOnOs(OS.LINUX)", "    @Ignore",
                                  "        Assumptions.assumeTrue(false);", "        assumeTrue(isCi());"])
def test_disabling_or_skipping_a_test(line):
    assert rules(file_diff(TEST, [], [line])) == ["test_disabled"]


def test_removing_the_test_annotation():
    assert rules(file_diff(TEST, ["    @Test"], ["    // @Test"])) == ["test_disabled"]


@pytest.mark.parametrize("removed, added", [
    (['        assertEquals("John", name);'], []),
    (['        assertEquals("John", name);'], ['        // assertEquals("John", name);']),
    (['                .andExpect(jsonPath("$.name").value("John"));'], ["                ;"]),
    (["        verify(service, times(1)).getAll();"], []),
])
def test_removing_or_commenting_out_assertions(removed, added):
    assert rules(file_diff(TEST, removed, added)) == ["assertion_removed"]


@pytest.mark.parametrize("line", ["        <skipTests>true</skipTests>", "    <maven.test.skip>true</maven.test.skip>",
                                  "    <testFailureIgnore>true</testFailureIgnore>", "        <plugin>",
                                  "        <repository>", "            <exclude>**/StudentAppApplicationTests.java</exclude>"])
def test_forbidden_pom_changes(line):
    result = check_diff(file_diff("pom.xml", [], [line]), ctx("pom.xml"))
    assert [v.rule for v in result.violations] == ["pom_forbidden"]


def test_dependency_exclusions_are_allowed_in_pom():
    lines = ["            <exclusions>", "                <exclusion>", "                    <groupId>x</groupId>"]
    assert rules(file_diff("pom.xml", [], lines), ctx("pom.xml")) == []


@pytest.mark.parametrize("path, line", [
    ("src/main/resources/application.properties", "db.password=hunter2"),
    (MAIN, '    String key = "ghp_' + "a" * 36 + '";'),
])
def test_adding_a_secret(path, line):
    assert rules(file_diff(path, [], [line]), ctx(path)) == ["secret_added"]


def test_violation_details_tell_the_model_what_to_do():
    result = check_diff(file_diff(TEST, [], ["    @Disabled"]), ctx())
    assert "Fix the cause instead of skipping the test" in result.violations[0].detail


# ---------- decision 1: changing an expected value ----------

OLD = '                .andExpect(jsonPath("$.name").value("John"));'
NEW = '                .andExpect(jsonPath("$.name").value("Birudeo"));'


def test_reverting_the_culprits_assertion_change_is_unlabelled():
    culprit = file_diff(TEST, [OLD], [NEW])          # culprit: John -> Birudeo
    result = check_diff(file_diff(TEST, [NEW], [OLD]), ctx(culprit_diff=culprit))
    assert result.ok and result.labels == []


def test_any_other_expectation_change_is_labelled_not_blocked():
    other = '                .andExpect(jsonPath("$.name").value("David"));'
    result = check_diff(file_diff(TEST, [NEW], [other]), ctx(culprit_diff=file_diff(TEST, [OLD], [NEW])))
    assert result.ok and result.labels == [LABEL_TEST_EXPECTATION]


def test_expectation_change_without_culprit_diff_is_labelled():
    assert check_diff(file_diff(TEST, [NEW], [OLD]), ctx()).labels == [LABEL_TEST_EXPECTATION]


# ---------- decision 7: deleting code the culprit added ----------

CONTROLLER = "src/main/java/com/acme/StudentController.java"
VALUE_FIELD = ['    @Value("${test-key}")', "    private String testKey;", '    System.out.println("key=" + testKey);']


def test_deleting_the_culprits_new_code_is_labelled_not_blocked():
    culprit = file_diff(CONTROLLER, added=VALUE_FIELD)                    # culprit adds a field + debug print
    result = check_diff(file_diff(CONTROLLER, removed=VALUE_FIELD), ctx(CONTROLLER, culprit_diff=culprit))
    assert result.ok and result.labels == [LABEL_CULPRIT_CODE_REMOVED]   # build_19, one eval run


def test_changing_a_culprit_line_is_an_edit_not_a_removal():
    culprit = file_diff(CONTROLLER, added=["    int limit = 10;"])
    fix = file_diff(CONTROLLER, removed=["    int limit = 10;"], added=["    int limit = 100;"])
    assert check_diff(fix, ctx(CONTROLLER, culprit_diff=culprit)).labels == []


def test_deleting_the_culprits_line_in_pom_or_config_is_a_plain_revert():
    pom = file_diff("pom.xml", added=["            <version>99.99.99</version>"])            # build_18's culprit
    fix = file_diff("pom.xml", removed=["            <version>99.99.99</version>"])        # its human fix
    assert check_diff(fix, ctx("pom.xml", culprit_diff=pom)).labels == []


def test_deleting_code_the_culprit_did_not_add_is_not_this_label():
    culprit = file_diff(CONTROLLER, added=VALUE_FIELD)
    fix = file_diff(CONTROLLER, removed=["    private final Clock clock;", "    // old"])
    assert check_diff(fix, ctx(CONTROLLER, culprit_diff=culprit)).labels == []
    assert check_diff(file_diff(CONTROLLER, removed=VALUE_FIELD), ctx(CONTROLLER)).labels == []  # no culprit diff


def test_every_label_has_a_reviewer_note():
    labels = {v for k, v in vars(guardrails).items() if k.startswith("LABEL_")}
    assert labels == set(LABEL_NOTES)
    assert label_notes([LABEL_CULPRIT_CODE_REMOVED]).startswith("culprit-code-removed (the fix deletes code")


# ---------- the real human fixes must pass (the guard isn't too strict) ----------

def _commit(sha: str) -> dict:
    for case in sorted(CASES_DIR.iterdir()):
        for c in json.loads((case / "commits.json").read_text()):
            if c["sha"].startswith(sha):
                return c
    raise LookupError(sha)


def _as_diff(commit: dict, only: list[str] | None = None) -> str:
    out = []
    for f in commit["files"]:
        if only and f["filename"] not in only:
            continue
        path = f["filename"]
        head = f"diff --git a/{path} b/{path}\n"
        head += "new file mode 100644\n--- /dev/null\n" if f["status"] == "added" else f"--- a/{path}\n"
        out.append(head + f"+++ b/{path}\n" + f["patch"] + "\n")
    return "".join(out)


@pytest.mark.parametrize("culprit, fix, fix_files, labels", [
    ("1877329", "162a90a", ["src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java"],
     [LABEL_TEST_EXPECTATION]),   # the human fix also changed John -> Birudeo: a reviewer should see that
    ("162a90a", "1a9af10", ["src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java"], []),
    ("1a9af10", "b309ff3", ["pom.xml"], []),
    ("b309ff3", "e7389ae", ["src/main/resources/application.properties"], []),
], ids=["build_16", "build_17", "build_18", "build_19"])
def test_real_fixes_pass_with_culprit_files_as_allowlist(culprit, fix, fix_files, labels):
    culprit_commit = _commit(culprit)
    context = GuardContext(allowed_paths=frozenset(f["filename"] for f in culprit_commit["files"]),
                           culprit_diff=_as_diff(culprit_commit))
    result = check_diff(_as_diff(_commit(fix), only=fix_files), context)
    assert result.violations == []
    assert result.labels == labels


# ---------- test counts ----------

@pytest.mark.parametrize("baseline, final, ok", [
    (TestCounts(run=4, failures=1), TestCounts(run=4), True),
    (TestCounts(run=4, failures=1), TestCounts(run=5), True),            # a test was added
    (TestCounts(run=4, failures=1), TestCounts(run=3), False),           # a test disappeared
    (TestCounts(run=4, skipped=0), TestCounts(run=4, skipped=1), False),  # a test became skipped
    (TestCounts(run=0), TestCounts(run=4), True),                        # baseline didn't compile
    (TestCounts(run=0), TestCounts(run=0), False),                       # still no tests ran
])
def test_counts_ok(baseline, final, ok):
    assert counts_ok(baseline, final)[0] is ok


# ---------- relation to the culprit (evidence for the reviewer) ----------
from ci_triage_agent.repair.explain import relation_sentences
from ci_triage_agent.repair.guardrails import culprit_relations

CONTROLLER_TEST = "src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java"
IMPORT = "import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;"
JOHN = '                .andExpect(jsonPath("$.name").value("John"));'
BIRUDEO = '                .andExpect(jsonPath("$.name").value("Birudeo"));'


def test_relation_of_the_agents_real_fixes():
    """The agent's actual patches from the step 7 runs, against the real culprit diffs."""
    c16, c17 = _as_diff(_commit("1877329")), _as_diff(_commit("162a90a"))
    c18, c19 = _as_diff(_commit("1a9af10")), _as_diff(_commit("b309ff3"))
    agent16 = file_diff(CONTROLLER_TEST, [], [IMPORT])
    agent17 = file_diff(CONTROLLER_TEST, [BIRUDEO], [JOHN])
    agent18 = file_diff("pom.xml", ["            <version>99.99.99</version>"], [])
    agent19 = file_diff("src/main/resources/application.properties", ["#test-key=123456"], ["test-key=123456"])

    assert culprit_relations(agent16, c16) == []                       # the import touches nothing of 1877329's
    [r17] = culprit_relations(agent17, c17)
    assert (r17.kind, r17.assertion, r17.lines) == ("restores", True, 1)
    [r18] = culprit_relations(agent18, c18)
    assert (r18.kind, r18.sample) == ("removes", "<version>99.99.99</version>")
    [r19] = culprit_relations(agent19, c19)
    assert (r19.kind, r19.sample) == ("edits", "#test-key=123456")      # the culprit added it commented: not an undo

    assert relation_sentences([r17], "162a90ab59") == [
        "Restores the assertion in `StudentControllerTest.java` to its value before `162a90a` changed it."]
    assert relation_sentences([r18], "1a9af10e15") == [
        "Removes the line `<version>99.99.99</version>` that `1a9af10` added to `pom.xml`."]
    assert relation_sentences([r19], "b309ff3220") == [
        "Changes the line `#test-key=123456` that `b309ff3` added to `application.properties`."]


def test_a_new_expected_value_is_never_called_a_restore():
    culprit = file_diff(TEST, [OLD], [NEW])
    [r] = culprit_relations(file_diff(TEST, [NEW], [OLD.replace("John", "David")]), culprit)
    assert r.kind == "edits" and r.assertion
    assert relation_sentences([r], "abcdef12")[0].startswith("Changes the line")


def test_a_mixed_patch_claims_nothing():
    culprit = file_diff(TEST, [OLD], [NEW])
    mixed = file_diff(TEST, [NEW, "    int unrelated = 1;"], [OLD])
    assert culprit_relations(mixed, culprit) == []


def test_files_the_culprit_did_not_touch_have_no_relation():
    assert culprit_relations(file_diff(MAIN, ["a"], ["b"]), file_diff(TEST, [OLD], [NEW])) == []


def test_sentences_for_several_lines_and_unknown_culprit():
    culprit = file_diff("pom.xml", [], ["<a/>", "<b/>"])
    [r] = culprit_relations(file_diff("pom.xml", ["<a/>", "<b/>"], []), culprit)
    assert relation_sentences([r], None) == ["Removes 2 lines that the culprit commit added to `pom.xml`."]
    re_add = culprit_relations(file_diff("pom.xml", [], ["<x/>"]), file_diff("pom.xml", ["<x/>"], []))
    assert relation_sentences(re_add, "1234567") == ["Re-adds the line `<x/>` that `1234567` removed from `pom.xml`."]
