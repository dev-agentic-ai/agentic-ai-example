# Eval results — 2026-12-07_105249

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

7 cases × 2 runs = 14 runs; scores pooled over all runs

| Metric | Score |
|---|---|
| Category (analyze_logs) | 13/14 (92.9%) |
| Key error found (analyze_logs) | 12/14 (85.7%) |
| Culprit correct (correlate_commits) | 13/14 (92.9%) |
| Abstained when it should (correlate_commits) | 5/6 (83.3%) |
| Fix names a real fix file (propose_fix) | 8/8 (100.0%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Commit window anchored to built SHA | 14/14 |
| Unstable cases | 2 of 7 |
| Avg seconds per run | 7.9 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug 2/2 ✅ | 1/2 ⚠️ | 1877329 → 1877329 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure 2/2 ✅ | 2/2 ✅ | 162a90a → 162a90a 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_18 | dependency | dependency → dependency 2/2 ✅ | 2/2 ✅ | 1a9af10 → 1a9af10 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_19 | spring_context | config → config 2/2 ✅ | 2/2 ✅ | b309ff3 → b309ff3 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_21 | oom | infra → infra 2/2 ✅ | 2/2 ✅ | null → null 2/2 ✅ | 2/2 ✅ | — | [80] |
| build_22 | oom | infra → infra ×1, test_failure ×1 1/2 ⚠️ | 1/2 ⚠️ | null → null ×1, 54f2cdd ×1 1/2 ⚠️ | 1/2 ⚠️ | — | [80] |
| build_23 | flaky | flaky → flaky 2/2 ✅ | 2/2 ✅ | null → null 2/2 ✅ | 2/2 ✅ | — | [80] |

## Unstable cases

- **build_16**: key_error: 1/2
- **build_22**: category: infra ×1, test_failure ×1; culprit: null ×1, 54f2cdd ×1; key_error: 1/2

## Details (failed attempts only)

### build_16 — attempt 1

- Category: code_bug · culprit: 1877329 · confidence: 0.98 · commit window: built_sha
- Key error line: `symbol:   method jsonPath(java.lang.String)`
- Correlation reasoning: This commit added StudentControllerTest.java, the file that fails test compilation because its jsonPath(String) reference is not defined or imported. The displayed patch is truncated, but no other listed commit changes that test file.
- Root cause: Commit 187732980328170725a1a0d0f77449c437b9830d added StudentControllerTest with an unqualified call to jsonPath(String), but did not import Spring MockMvc's static jsonPath matcher. The Java compiler could not resolve the call, so Maven stopped at testCompile before running any tests.

### build_22 — attempt 2

- Category: test_failure · culprit: 54f2cdd · confidence: 0.78 · commit window: built_sha
- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit introduced the failing shouldReturnExpectedResponse test in StudentAppApplicationTests.java. Its full response logic is truncated in the diff, so the cause of the FAILURE response cannot be confirmed. The earlier commit e7389aea8f1b0fed1e2b05b32b5689f42ba82432 separately introduced OOMTest, which continuously allocates memory and could explain the heap exhaustion.
- Root cause: The suspected commit added the test that now fails: on at least one run, `shouldReturnExpectedResponse` produced `FAILURE` when it expected `SUCCESS`. The diff ends before the response logic, so it is not possible to tell whether the test's attempt counter, its setup, or the application caused the mismatch. The fork's heap exhaustion may be a separate failure: the earlier `OOMTest` continuously al
