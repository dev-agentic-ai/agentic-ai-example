# Eval results — 2026-12-06_154647

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

| Metric | Score |
|---|---|
| Category (analyze_logs) | 6/7 (85.7%) |
| Key error found (analyze_logs) | 6/7 (85.7%) |
| Culprit correct (correlate_commits) | 6/7 (85.7%) |
| Abstained when it should (correlate_commits) | 2/3 (66.7%) |
| Fix names a real fix file (propose_fix) | 4/4 (100.0%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Avg seconds per case | 8.2 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug ✅ | ✅ | 1877329 → 1877329 ✅ | — | ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure ✅ | ✅ | 162a90a → 162a90a ✅ | — | ✅ | [80] |
| build_18 | dependency | dependency → dependency ✅ | ✅ | 1a9af10 → 1a9af10 ✅ | — | ✅ | [80] |
| build_19 | spring_context | config → config ✅ | ✅ | b309ff3 → b309ff3 ✅ | — | ✅ | [80] |
| build_21 | oom | infra → test_failure ❌ | ✅ | null → e7389ae ❌ | ❌ | — | [80] |
| build_22 | oom | infra → infra ✅ | ✅ | null → null ✅ | ✅ | — | [80] |
| build_23 | flaky | flaky → flaky ✅ | ❌ | null → null ✅ | ✅ | — | [80] |

## Details

### build_16

- Key error line: `[ERROR] /var/jenkins_home/workspace/Student-APP-CI/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java:[40,28] cannot find symbol`
- Confidence: 0.98
- Correlation reasoning: This commit added StudentControllerTest.java, the file where compilation fails on the undefined jsonPath(String) call. The supplied patch is truncated, so the exact call and imports are not visible.
- Root cause: The new StudentControllerTest calls jsonPath(String), but the compiler cannot resolve that method. For a MockMvc response assertion, jsonPath is a static method on MockMvcResultMatchers.

### build_17

- Key error line: `[ERROR]   StudentControllerTest.getById:64 JSON path "$.name" expected:<Birudeo> but was:<John>`
- Confidence: 0.99
- Correlation reasoning: This commit modifies the name assertion in StudentControllerTest.getById, the exact assertion reported as failing. The patch is truncated, so the old and new expected values are not visible.
- Root cause: The getById test expects the response name to be `Birudeo`, but GET /student/1 returns `John`. The suspected commit touches the failing assertion, but the truncated diff does not show what changed or establish which name is intended.

### build_18

- Key error line: `Could not find artifact org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 in central (https://repo.maven.apache.org/maven2)`
- Confidence: 0.99
- Correlation reasoning: This commit adds version 99.99.99 to the spring-boot-starter-webmvc dependency in pom.xml, exactly matching the artifact and version Maven failed to resolve.
- Root cause: The commit pinned spring-boot-starter-webmvc to version 99.99.99 in pom.xml, overriding the version Maven previously used. Maven Central does not have that version, so the build stops during dependency resolution, before any tests run.

### build_19

- Key error line: `Caused by: org.springframework.util.PlaceholderResolutionException: Could not resolve placeholder 'test-key' in value "${test-key}"`
- Confidence: 0.96
- Correlation reasoning: This commit adds @Value("${test-key}") to StudentController, requiring the property during context initialization. The only test-key entry added to application.properties is commented out, matching the unresolved placeholder error.
- Root cause: The commit made `StudentController` require `test-key` through `@Value("${test-key}")`. The only entry shown in `application.properties` is commented out, so Spring cannot resolve the placeholder when `contextLoads` creates the controller. The application context fails to start, which fails the Maven build.

### build_21

- Key error line: `[ERROR] java.lang.OutOfMemoryError: Java heap space`
- Confidence: 0.78
- Correlation reasoning: This commit adds OOMTest.java, which continuously retains 1 MB arrays in an infinite loop. It also limits the Surefire test JVM heap to 64 MB in pom.xml, directly explaining the reported heap exhaustion.
- Root cause: OOMTest allocates 1 MiB byte arrays in an infinite loop and keeps every array in a static list, so the garbage collector cannot reclaim them. The same commit caps the Surefire test JVM heap at 64 MiB, making it run out of memory sooner. Raising the heap limit would only delay the failure.

### build_22

- Key error line: `[ERROR] java.lang.OutOfMemoryError: Java heap space`
- Confidence: 0.76
- Correlation reasoning: Failure classified as 'infra', which isn't caused by a code change; no commit blamed.
- Root cause: The JVM that Maven Surefire forked to run tests exhausted its Java heap, causing the test goal to fail. The log also reports a response assertion failure in StudentAppApplicationTests, but it does not establish whether that failure is related to the heap exhaustion. There is not enough evidence to identify a culprit commit or determine why the fork ran out of heap.

### build_23

- Key error line: `expected: <SUCCESS> but was: <FAILURE>`
- Confidence: 0.99
- Correlation reasoning: Failure classified as 'flaky', which isn't caused by a code change; no commit blamed.
- Root cause: A test in StudentAppApplicationTests.java returned FAILURE instead of SUCCESS on the first run, then passed on rerun. This confirms intermittent behavior, but the assertion alone does not explain why the operation failed. No culprit commit was identified; that does not rule out a code regression.
