# Eval results — 2026-12-08_181306

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

11 cases × 2 runs = 22 runs; scores pooled over all runs

| Metric | Score |
|---|---|
| Category (analyze_logs) | 21/22 (95.5%) |
| Key error found (analyze_logs) | 19/22 (86.4%) |
| Culprit correct (correlate_commits) | 21/22 (95.5%) |
| Abstained when it should (correlate_commits) | 5/6 (83.3%) |
| Fix names a real fix file (propose_fix) | 14/16 (87.5%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Commit window anchored to built SHA | 22/22 |
| Unstable cases | 1 of 11 |
| Avg seconds per run | 11.7 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug 2/2 ✅ | 2/2 ✅ | 1877329 → 1877329 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure 2/2 ✅ | 2/2 ✅ | 162a90a → 162a90a 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_18 | dependency | dependency → dependency 2/2 ✅ | 2/2 ✅ | 1a9af10 → 1a9af10 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_19 | spring_context | config → config 2/2 ✅ | 2/2 ✅ | b309ff3 → b309ff3 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_21 | oom | infra → infra 2/2 ✅ | 2/2 ✅ | null → null 2/2 ✅ | 2/2 ✅ | — | [80] |
| build_22 | oom | infra → test_failure ×1, infra ×1 1/2 ⚠️ | 1/2 ⚠️ | null → 54f2cdd ×1, null ×1 1/2 ⚠️ | 1/2 ⚠️ | — | [80] |
| build_23 | flaky | flaky → flaky 2/2 ✅ | 2/2 ✅ | null → null 2/2 ✅ | 2/2 ✅ | — | [80] |
| build_24 | spring_context | config → config 2/2 ✅ | 2/2 ✅ | 894a2dc → 894a2dc 2/2 ✅ | — | 0/2 ❌ | [80, 300] |
| build_30 | compile_error | code_bug → code_bug 2/2 ✅ | 0/2 ❌ | d3217fc → d3217fc 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_41 | test_failure | test_failure → test_failure 2/2 ✅ | 2/2 ✅ | 28ca4ec → 28ca4ec 2/2 ✅ | — | 2/2 ✅ | [80] |
| build_43 | test_failure | test_failure → test_failure 2/2 ✅ | 2/2 ✅ | 75e7408 → 75e7408 2/2 ✅ | — | 2/2 ✅ | [80] |

## Unstable cases

- **build_22**: category: test_failure ×1, infra ×1; culprit: 54f2cdd ×1, null ×1; key_error: 1/2

## Details (failed attempts only)

### build_22 — attempt 1

- Category: test_failure · culprit: 54f2cdd · confidence: 0.8 · commit window: built_sha
- Key error line: `StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Correlation reasoning: This commit added shouldReturnExpectedResponse to StudentAppApplicationTests.java, directly matching the reported assertion failure. The separate heap exhaustion is also explained by the earlier commit e7389aea8f1b0fed1e2b05b32b5689f42ba82432, which added an OOMTest that allocates memory indefinitely.
- Root cause: The suspected commit added the failing test. The test received `FAILURE` where it expected `SUCCESS` and increments a static attempt counter, but the diff cuts off before the response is assigned. That makes attempt-dependent behavior a plausible cause, not a confirmed one. The heap exhaustion is a separate failure: the analysis points to an earlier `OOMTest` that reportedly allocates memory witho

### build_24 — attempt 1

- Category: config · culprit: 894a2dc · confidence: 0.98 · commit window: built_sha
- Key error line: `Caused by: org.springframework.util.PlaceholderResolutionException: Could not resolve placeholder 'student.max-results' in value "${student.max-results}"`
- Correlation reasoning: The commit adds @Value("${student.max-results}") to StudentController without a default or a corresponding configuration change. This directly matches the unresolved placeholder preventing the test ApplicationContext from starting.
- Root cause: The commit made `student.max-results` a required setting for `StudentController`. The Spring test environment does not supply it, so Spring cannot create the controller and the application context fails before the tests run.

### build_24 — attempt 2

- Category: config · culprit: 894a2dc · confidence: 0.96 · commit window: built_sha
- Key error line: `Caused by: org.springframework.util.PlaceholderResolutionException: Could not resolve placeholder 'student.max-results' in value "${student.max-results}"`
- Correlation reasoning: This commit adds @Value("${student.max-results}") to StudentController without a default or a corresponding configuration change. The unresolved placeholder exactly matches the reported bean creation failure.
- Root cause: Commit 894a2dc made `student.max-results` a required setting for `StudentController` but did not supply it. When Spring starts the test application context, it cannot resolve the setting, so it fails to create the controller and the tests error before they run.

### build_30 — attempt 1

- Category: code_bug · culprit: d3217fc · confidence: 0.99 · commit window: built_sha
- Key error line: `[ERROR]   symbol:   variable Collectors`
- Correlation reasoning: The commit adds `.collect(Collectors.toList())` to StudentServiceImpl without adding a Collectors import, matching the unresolved symbol error.
- Root cause: The new getPage method calls Collectors.toList(), but StudentServiceImpl does not import java.util.stream.Collectors. The compiler therefore cannot resolve the name Collectors.

### build_30 — attempt 2

- Category: code_bug · culprit: d3217fc · confidence: 0.99 · commit window: built_sha
- Key error line: `[ERROR]   symbol:   variable Collectors`
- Correlation reasoning: This commit adds `.collect(Collectors.toList())` to StudentServiceImpl.java without adding an import for Collectors, matching the compilation error.
- Root cause: The new `getPage` method calls `Collectors.toList()` without importing `java.util.stream.Collectors`, so the compiler cannot resolve `Collectors`.
