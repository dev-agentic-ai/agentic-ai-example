# Eval results — 2026-12-06_173317

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

7 cases × 3 runs = 21 runs; scores pooled over all runs

| Metric | Score |
|---|---|
| Category (analyze_logs) | 17/21 (81.0%) |
| Key error found (analyze_logs) | 19/21 (90.5%) |
| Culprit correct (correlate_commits) | 18/21 (85.7%) |
| Abstained when it should (correlate_commits) | 6/9 (66.7%) |
| Fix names a real fix file (propose_fix) | 12/12 (100.0%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Unstable cases | 3 of 7 |
| Avg seconds per run | 8.0 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug ×2, test_failure ×1 2/3 ⚠️ | 3/3 ✅ | 1877329 → 1877329 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure 3/3 ✅ | 3/3 ✅ | 162a90a → 162a90a 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_18 | dependency | dependency → dependency 3/3 ✅ | 3/3 ✅ | 1a9af10 → 1a9af10 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_19 | spring_context | config → config 3/3 ✅ | 3/3 ✅ | b309ff3 → b309ff3 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_21 | oom | infra → infra ×2, config ×1 2/3 ⚠️ | 3/3 ✅ | null → null ×2, e7389ae ×1 2/3 ⚠️ | 2/3 ⚠️ | — | [80] |
| build_22 | oom | infra → test_failure ×2, infra ×1 1/3 ⚠️ | 1/3 ⚠️ | null → 54f2cdd ×2, null ×1 1/3 ⚠️ | 1/3 ⚠️ | — | [80] |
| build_23 | flaky | flaky → flaky 3/3 ✅ | 3/3 ✅ | null → null 3/3 ✅ | 3/3 ✅ | — | [80] |

## Unstable cases

- **build_16**: category: code_bug ×2, test_failure ×1
- **build_21**: category: infra ×2, config ×1; culprit: null ×2, e7389ae ×1
- **build_22**: category: test_failure ×2, infra ×1; culprit: 54f2cdd ×2, null ×1; key_error: 1/3

## Details (failed attempts only)

### build_16 — attempt 2

- Category: test_failure · culprit: 1877329 · confidence: 0.98
- Key error line: `[ERROR] /var/jenkins_home/workspace/Student-APP-CI/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java:[40,28] cannot find symbol`
- Correlation reasoning: This commit added StudentControllerTest.java, the test file containing the unresolved jsonPath(String) call reported by the compiler. The provided patch is truncated, so the precise import issue is not visible.
- Root cause: The commit added a MockMvc test that calls `jsonPath(...)` without a matching method in scope. `jsonPath` is a static Spring MVC test helper, not a method on `StudentControllerTest`, so Maven stops at test compilation. The truncated diff does not show whether the static import is missing or incorrect.

### build_21 — attempt 1

- Category: config · culprit: e7389ae · confidence: 0.88
- Key error line: `[ERROR] java.lang.OutOfMemoryError: Java heap space`
- Correlation reasoning: This commit added OOMTest, which continuously retains 1 MB byte arrays until the heap is exhausted. It also configured the Surefire test JVM with a 64 MB maximum heap in pom.xml, matching the reported failure.
- Root cause: The commit added OOMTest to the regular Maven test suite. The test loops forever, allocating 1 MiB byte arrays and keeping them in a static list so the garbage collector cannot reclaim them. Surefire's new 64 MiB heap limit makes the failure happen sooner, but increasing the heap would only delay it.

### build_22 — attempt 1

- Category: test_failure · culprit: 54f2cdd · confidence: 0.85
- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit added shouldReturnExpectedResponse to StudentAppApplicationTests.java, matching the reported failing test. The patch is truncated before the response and assertion logic, so the exact cause of the mismatch is not visible. The earlier commit e7389aea introduced a separate OOM test, which may explain the heap exhaustion.
- Root cause: The suspected commit added a test that expected `SUCCESS` but received `FAILURE`. The visible part of the test increments a static attempt counter, which can carry state across Surefire retries in the same JVM. The diff ends before the response is assigned, so it does not establish whether the counter caused the mismatch. The fork's heap exhaustion is a separate symptom; the available evidence doe

### build_22 — attempt 2

- Category: test_failure · culprit: 54f2cdd · confidence: 0.78
- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit adds shouldReturnExpectedResponse to StudentAppApplicationTests.java, matching the reported failing test. The test diff is truncated, so its response logic cannot be verified. Separately, the earlier commit e7389aea8f1b0fed1e2b05b32b5689f42ba82432 added an OOMTest that allocates memory indefinitely, which likely explains the heap exhaustion.
- Root cause: Commit 54f2cdd introduced the test that failed: shouldReturnExpectedResponse received FAILURE where it expected SUCCESS. The diff shows that the test counts executions in a static field, but it cuts off before the response logic, so it is not clear whether the counter affects the result or why the assertion failed. The forked JVM's heap exhaustion is likely a separate issue: an earlier commit adde
