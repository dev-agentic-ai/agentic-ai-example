# Eval results — 2026-12-06_152835

Models: analyze=`openai:gpt-6-luna`, correlate=`openai:gpt-6.1-terra`, fix=`openai:gpt-6.2-sol`

| Metric | Score |
|---|---|
| Category (analyze_logs) | 6/7 (85.7%) |
| Key error found (analyze_logs) | 5/7 (71.4%) |
| Culprit correct (correlate_commits) | 4/7 (57.1%) |
| Abstained when it should (correlate_commits) | 0/3 (0.0%) |
| Fix names a real fix file (propose_fix) | 4/4 (100.0%) |
| **Hallucinated SHAs** (must be 0) | **0** |
| Crashed runs | 0 |
| Avg seconds per case | 9.4 |

| Case | Class | Category (exp → got) | Key err | Culprit (exp → got) | Abstain | Fix file | Log fetches |
|---|---|---|---|---|---|---|---|
| build_16 | compile_error | code_bug → code_bug ✅ | ✅ | 1877329 → 1877329 ✅ | — | ✅ | [80] |
| build_17 | test_failure | test_failure → test_failure ✅ | ✅ | 162a90a → 162a90a ✅ | — | ✅ | [80] |
| build_18 | dependency | dependency → dependency ✅ | ✅ | 1a9af10 → 1a9af10 ✅ | — | ✅ | [80] |
| build_19 | spring_context | config → config ✅ | ✅ | b309ff3 → b309ff3 ✅ | — | ✅ | [80] |
| build_21 | oom | infra → infra ✅ | ✅ | null → e7389ae ❌ | ❌ | — | [80] |
| build_22 | oom | infra → test_failure ❌ | ❌ | null → 54f2cdd ❌ | ❌ | — | [80] |
| build_23 | flaky | flaky → flaky ✅ | ❌ | null → 54f2cdd ❌ | ❌ | — | [80] |

## Details

### build_16

- Key error line: `[ERROR] /var/jenkins_home/workspace/Student-APP-CI/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java:[40,28] cannot find symbol`
- Confidence: 0.98
- Correlation reasoning: This commit added StudentControllerTest.java, the file where test compilation fails on the unresolved jsonPath(String) call. The provided patch is truncated, so the exact missing import or definition is not visible.
- Root cause: The commit added a MockMvc test that calls `jsonPath(String)` without a qualifier, but Java cannot resolve that method in `StudentControllerTest`. This stops Maven during `testCompile`, before any tests run. The most likely cause is a missing or incorrect static import, but the diff is truncated before the full import list.

### build_17

- Key error line: `StudentControllerTest.getById:64 JSON path "$.name" expected:<Birudeo> but was:<John>`
- Confidence: 0.99
- Correlation reasoning: This commit modifies the failing name assertion in StudentControllerTest.getById and adds the jsonPath import needed to run it. The patch is truncated, so the exact assertion change is not visible.
- Root cause: `StudentControllerTest.getById` expects the response name to be `Birudeo`, but `/student/1` returns `John`. The suspected commit touches the failing assertion, but the truncated diff does not show the full change or the test setup, so it is not clear whether the assertion or the test data is wrong.

### build_18

- Key error line: `[ERROR] 	Could not find artifact org.springframework.boot:spring-boot-starter-webmvc:jar:99.99.99 in central (https://repo.maven.apache.org/maven2)`
- Confidence: 0.98
- Correlation reasoning: This commit adds version 99.99.99 to the spring-boot-starter-webmvc dependency in pom.xml, exactly matching the artifact Maven could not resolve.
- Root cause: Commit 1a9af10 added an explicit version of 99.99.99 to spring-boot-starter-webmvc in pom.xml. That overrides Spring Boot’s managed version and tells Maven to fetch a version that Maven Central does not have, so the build stops before tests run.

### build_19

- Key error line: `Caused by: org.springframework.util.PlaceholderResolutionException: Could not resolve placeholder 'test-key' in value "${test-key}"`
- Confidence: 0.97
- Correlation reasoning: This commit adds `@Value("${test-key}")` to StudentController, requiring the property during context initialization. Its addition to application.properties is commented out (`#test-key=123456`), matching the unresolved-placeholder error.
- Root cause: The commit made `test-key` a required Spring property by adding `@Value("${test-key}")` to `StudentController`. The only entry shown in `application.properties` is commented out, so Spring cannot resolve the placeholder when it creates the controller. That stops the application context from loading and causes `contextLoads` to fail. The Maven dependency change is unrelated to this error.

### build_21

- Key error line: `[ERROR] java.lang.OutOfMemoryError: Java heap space`
- Confidence: 0.72
- Correlation reasoning: This commit added OOMTest, which indefinitely retains 1 MB arrays, and configured the Surefire JVM with a 64 MB maximum heap in pom.xml. Both changes directly match the reported heap exhaustion while running OOMTest.
- Root cause: The commit added an OOMTest that keeps allocating 1 MiB arrays and storing them in a static list. Because the list holds on to every array and the loop never stops, the garbage collector cannot reclaim that memory and the test eventually exhausts any finite heap. The new 64 MiB Surefire heap cap makes the failure happen sooner; raising the cap would only delay it.

### build_22

- Key error line: `[ERROR]   StudentAppApplicationTests.shouldReturnExpectedResponse:27 expected: <SUCCESS> but was: <FAILURE>`
- Confidence: 0.82
- Correlation reasoning: This commit added the failing shouldReturnExpectedResponse test to StudentAppApplicationTests.java and configured test reruns in pom.xml. The test body is truncated in the provided diff, so the exact reason it returns FAILURE is not visible. The earlier OOMTest addition separately explains the reported heap exhaustion.
- Root cause: The new shouldReturnExpectedResponse test failed because it received FAILURE where it expected SUCCESS. The visible part of the test increments a static counter, so that counter can carry over between reruns in the same JVM. The code that sets the response is missing from the diff, though, so it is not clear whether the counter caused the mismatch or the application returned an unexpected result. 

### build_23

- Key error line: `org.opentest4j.AssertionFailedError: expected: <SUCCESS> but was: <FAILURE>`
- Confidence: 0.98
- Correlation reasoning: This commit adds an attempt-counting response test to StudentAppApplicationTests.java and configures Maven Surefire to rerun failing tests. Both changes match the reported first-run assertion failure and successful retry, although the test's response logic is truncated in the provided diff.
- Root cause: The new test appears to produce a response based on a static attempt counter rather than on application behavior. Surefire reruns the failed test in the same JVM, so the retry can see a higher counter value and pass. This explains the observed failure followed by a pass, but the diff cuts off the response logic, so the exact condition is unconfirmed.
