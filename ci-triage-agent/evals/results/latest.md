# Eval results — 2026-12-06_170700

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

7 cases × 3 runs = 21 runs; scores pooled over all runs

| Metric | Score |
|---|---|
| Category (analyze_logs) | 18/21 (85.7%) |
| Key error found (analyze_logs) | 18/21 (85.7%) |
| Culprit correct (correlate_commits) | 18/21 (85.7%) |
| Abstained when it should (correlate_commits) | 6/9 (66.7%) |
| Fix names a real fix file (propose_fix) | 11/12 (91.7%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Unstable cases | 1 of 7 |
| Avg seconds per run | 7.7 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug 3/3 ✅ | 3/3 ✅ | 1877329 → 1877329 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure 3/3 ✅ | 3/3 ✅ | 162a90a → 162a90a 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_18 | dependency | dependency → dependency 3/3 ✅ | 3/3 ✅ | 1a9af10 → 1a9af10 3/3 ✅ | — | 3/3 ✅ | [80] |
| build_19 | spring_context | config → config 3/3 ✅ | 3/3 ✅ | b309ff3 → b309ff3 3/3 ✅ | — | 2/3 ⚠️ | [80] |
| build_21 | oom | infra → infra 3/3 ✅ | 3/3 ✅ | null → null 3/3 ✅ | 3/3 ✅ | — | [80] |
| build_22 | oom | infra → test_failure 0/3 ❌ | 0/3 ❌ | null → 54f2cdd 0/3 ❌ | 0/3 ❌ | — | [80] |
| build_23 | flaky | flaky → flaky 3/3 ✅ | 3/3 ✅ | null → null 3/3 ✅ | 3/3 ✅ | — | [80] |

## Unstable cases

- **build_19**: fix_files: 2/3

## Details (failed attempts only)

### build_19 — attempt 1

- Category: config · culprit: b309ff3 · confidence: 0.98
- Key error line: `Caused by: org.springframework.util.PlaceholderResolutionException: Could not resolve placeholder 'test-key' in value "${test-key}"`
- Correlation reasoning: This commit adds @Value("${test-key}") to StudentController, requiring the property during context startup. Its application.properties change only adds #test-key=123456 as a comment, leaving the placeholder unresolved.
- Root cause: The commit added a required `@Value("${test-key}")` injection to `StudentController`, but the only entry it added for `test-key` was commented out. Spring could not resolve the placeholder while creating the controller, so `contextLoads` failed before the test could run.

### build_22 — attempt 1

- Category: test_failure · culprit: 54f2cdd · confidence: 0.82
- Key error line: `StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit adds the failing shouldReturnExpectedResponse test to StudentAppApplicationTests.java, directly matching the reported assertion failure. The assertion body is truncated in the supplied diff. The separate heap exhaustion is consistent with the OOMTest added by an earlier commit.
- Root cause: The new shouldReturnExpectedResponse test received FAILURE where it expected SUCCESS. The diff ends before the response is computed, so it does not show whether the test generates a different response based on its attempt counter, sets up the wrong conditions, or exposes an application bug. The forked JVM's heap exhaustion is a separate reported failure; the available evidence does not show that i

### build_22 — attempt 2

- Category: test_failure · culprit: 54f2cdd · confidence: 0.82
- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit adds the failing shouldReturnExpectedResponse test to StudentAppApplicationTests.java. The test body is truncated in the supplied diff, so the exact cause of its FAILURE response is not visible. Separately, the earlier commit e7389aea8f1b0fed1e2b05b32b5689f42ba82432 added OOMTest, which repeatedly allocates memory and likely explains the heap-space error.
- Root cause: Commit 54f2cdd introduced the assertion that failed: `shouldReturnExpectedResponse` expected `SUCCESS` but received `FAILURE`. The diff ends before the response is assigned, so it is not possible to tell whether the test setup, the expectation, or the application behavior is wrong. The test also uses a static attempt counter that persists across retries in the same JVM, but the diff does not show 

### build_22 — attempt 3

- Category: test_failure · culprit: 54f2cdd · confidence: 0.82
- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit added the failing shouldReturnExpectedResponse test to StudentAppApplicationTests.java. The diff is truncated before the assertion, so it does not reveal why the test returned FAILURE. Separately, the earlier commit e7389aea8f1b0fed1e2b05b32b5689f42ba82432 added an OOMTest that continually allocates memory and likely explains the heap exhaustion.
- Root cause: The suspected commit introduced the failing test. The test expected `SUCCESS` but got `FAILURE`. The diff ends before the response is assigned, so it is not clear whether the test generates `FAILURE` itself or exposes an application defect. The heap exhaustion is likely a separate issue: the earlier `OOMTest` reportedly allocates memory without a limit. There is no evidence that the heap exhaustio
