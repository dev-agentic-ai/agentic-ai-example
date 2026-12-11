#!/usr/bin/env bash
# make_repair_cases.sh: rebuild repair eval cases B and C cleanly, and give case D its fix.
#
# See docs/repair-eval-cases.md. Run it from anywhere, one case at a time:
#
#   bash scripts/make_repair_cases.sh /path/to/student-app b    # case B: fail -> pass
#   bash scripts/make_repair_cases.sh /path/to/student-app c    # case C: fail -> pass
#   bash scripts/make_repair_cases.sh /path/to/student-app d    # case D: its fix (pass)
#
# B and C start from case A's fix (c6c3293, green), so each failing build has
# exactly one bug. D's culprit (d3217fc, build_30) is already good; it only
# needs a fix commit that builds green.
#
# After every push the script waits for you to start the Jenkins build of that
# branch, then checks through the Jenkins API (credentials from .env) that the
# build used the pushed commit and ended as expected. It stops on any surprise,
# so a checkout error or a second bug can't slip into a case again.

set -euo pipefail

APP="${1:?usage: make_repair_cases.sh /path/to/student-app b|c|d}"
PART="${2:?usage: make_repair_cases.sh /path/to/student-app b|c|d}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"

set -a; . "$HERE/.env"; set +a          # JENKINS_URL, JENKINS_USER, JENKINS_API_TOKEN
export JENKINS_JOB="${JENKINS_JOB:-Student-APP-CI}"

A_FIX=c6c3293e94bb030750dff265a4a85419758845a4       # case A fixed: green
D_CULPRIT=d3217fc1b1c59fc7d84342b7cf889eb1b6411ad2   # case D culprit: build_30

CONTROLLER=src/main/java/com/saatvik/studentapp/controller/StudentController.java
SERVICE=src/main/java/com/saatvik/studentapp/service/StudentService.java
IMPL=src/main/java/com/saatvik/studentapp/service/impl/StudentServiceImpl.java
IMPL_TEST=src/test/java/com/saatvik/studentapp/service/impl/StudentServiceImplTest.java

cd "$APP"
[ -z "$(git status --porcelain)" ] || { echo "STOP: $APP has uncommitted changes"; exit 1; }
git fetch -q origin

# Replace text that must occur exactly once (keeps line endings as they are).
replace() {
  python3 - "$1" "$2" "$3" <<'PY'
import sys
path, old, new = sys.argv[1:]
with open(path, newline="") as f:
    text = f.read()
n = text.count(old)
if n != 1:
    sys.exit(f"STOP: {path}: expected 1 match of {old!r}, found {n}")
with open(path, "w", newline="") as f:
    f.write(text.replace(old, new, 1))
PY
}

new_branch() {   # name, start commit
  if git rev-parse -q --verify "refs/remotes/origin/$1" >/dev/null || git rev-parse -q --verify "refs/heads/$1" >/dev/null; then
    echo "STOP: branch $1 already exists (local or on GitHub). Delete it or pick another name."; exit 1
  fi
  git switch -q -c "$1" "$2"
  echo "== $1 from ${2:0:7}"
}

commit_push() {  # message
  git add -A
  git commit -q -m "$1"
  git push -q -u origin "$(git branch --show-current)"
}

# Wait for the Jenkins build of the pushed commit and check its result.
expect_build() { # SUCCESS | FAILURE
  local want=$1 sha branch
  sha=$(git rev-parse HEAD); branch=$(git branch --show-current)
  echo
  echo ">>> Pushed $branch @ ${sha:0:7}: \"$(git log -1 --format=%s)\""
  echo ">>> Build branch '$branch' in Jenkins now. Expected: $want"
  read -r -p "    Press Enter when that build has finished... " _
  python3 - "$sha" "$want" <<'PY'
import base64, json, os, sys, urllib.request
sha, want = sys.argv[1], sys.argv[2]
base = os.environ["JENKINS_URL"].rstrip("/")
req = urllib.request.Request(f"{base}/job/{os.environ['JENKINS_JOB']}/lastBuild/api/json")
token = f"{os.environ['JENKINS_USER']}:{os.environ['JENKINS_API_TOKEN']}".encode()
req.add_header("Authorization", "Basic " + base64.b64encode(token).decode())
b = json.load(urllib.request.urlopen(req, timeout=20))
built = next((a["lastBuiltRevision"]["SHA1"] for a in b.get("actions") or []
              if a and "lastBuiltRevision" in a), None)
print(f"    Jenkins #{b['number']}: {b.get('result')} at {(built or 'no commit')[:7]}")
if b.get("building"):
    sys.exit("STOP: the build is still running. Wait, then check it by hand before going on.")
if built != sha:
    sys.exit(f"STOP: Jenkins' last build didn't build {sha[:7]} (checkout error, or another branch?). "
             "Rebuild this branch, then check it by hand.")
if b["result"] != want:
    sys.exit(f"STOP: expected {want}, got {b['result']}. Read the build log before going on.")
if want == "FAILURE":
    print(f"    ok. For evals/cases.csv:  build_{b['number']},{b['url']},,")
else:
    print(f"    ok. Fix commit: {sha[:7]} ({sha})")
PY
}

case "$PART" in
b)  # ---- Case B: bug in a new feature (search doesn't ignore case) ----
    new_branch eval/repair-06 "$A_FIX"
    replace "$SERVICE" "    Student getById(Long id);
" "    Student getById(Long id);

    /** Students whose name starts with {@code prefix}, ignoring case. */
    List<Student> searchByName(String prefix);
"
    replace "$IMPL" "        return studentDao.findById(id).map(Student::new).orElseThrow();
    }
" "        return studentDao.findById(id).map(Student::new).orElseThrow();
    }

    @Override
    public List<Student> searchByName(String prefix) {
        return getAll().stream()
                .filter(s -> s.getName().startsWith(prefix))
                .toList();
    }
"
    mkdir -p "$(dirname "$IMPL_TEST")"
    cat > "$IMPL_TEST" <<'JAVA'
package com.saatvik.studentapp.service.impl;

import com.saatvik.studentapp.dao.StudentDao;
import com.saatvik.studentapp.dto.Student;
import com.saatvik.studentapp.entity.StudentEntity;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class StudentServiceImplTest {

    private final StudentDao studentDao = mock(StudentDao.class);
    private final StudentServiceImpl service = new StudentServiceImpl(studentDao);

    private static StudentEntity entity(long id, String name) {
        StudentEntity e = new StudentEntity();
        e.setId(id);
        e.setName(name);
        return e;
    }

    @Test
    void searchByNameIgnoresCase() {
        when(studentDao.findAll()).thenReturn(List.of(entity(1L, "John"), entity(2L, "David"), entity(3L, "johanna")));

        List<String> names = service.searchByName("jo").stream().map(Student::getName).toList();

        assertEquals(List.of("John", "johanna"), names);
    }
}
JAVA
    commit_push "add case-insensitive name search"
    expect_build FAILURE     # expected: <[John, johanna]> but was: <[johanna]>

    replace "$IMPL" ".filter(s -> s.getName().startsWith(prefix))" \
                    ".filter(s -> s.getName().toLowerCase().startsWith(prefix.toLowerCase()))"
    commit_push "make name search ignore case"
    expect_build SUCCESS
    ;;

c)  # ---- Case C: off-by-one breaks the existing getAll test ----
    new_branch eval/repair-07 "$A_FIX"
    replace "$CONTROLLER" "        return studentService.getAll().stream().limit(maxResults).toList();" \
"        return studentService.getAll().stream()
                .filter(s -> s.getId() > 1)
                .limit(maxResults)
                .toList();"
    commit_push "hide the placeholder student (id 0) from the list"
    expect_build FAILURE     # JSON path "$.length()" expected:<2> but was:<1>

    replace "$CONTROLLER" ".filter(s -> s.getId() > 1)" ".filter(s -> s.getId() > 0)"
    commit_push "fix off-by-one in placeholder filter"
    expect_build SUCCESS
    ;;

d)  # ---- Case D: the fix for d3217fc (import + 0-based offset) ----
    new_branch eval/repair-08 "$D_CULPRIT"
    replace "$IMPL" "import java.util.List;
" "import java.util.List;
import java.util.stream.Collectors;
"
    replace "$IMPL" ".skip((long) (page-1 ) * size)" ".skip((long) page * size)"
    commit_push "fix paging: import and 0-based offset"
    expect_build SUCCESS
    ;;

*)  echo "unknown part '$PART': use b, c or d"; exit 1 ;;
esac

echo
echo "Done with case $PART."
