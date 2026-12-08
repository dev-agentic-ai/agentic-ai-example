# End-to-end eval — 2026-12-08_175947

Triage + repair on the frozen cases · 11 runs · repair `google_genai:gemini-3.5-flash-lite` · analyze `google_genai:gemini-3.5-flash-lite` · correlate `google_genai:gemini-3.5-flash-lite` · fix `google_genai:gemini-3.5-flash-lite`

| Metric | Score |
|---|---|
| **Right outcome for the case** | **9/11 (81.8%)** |
| Repairable runs: fixed cleanly | 6/8 |
| ... fixed with a reviewer label / not fixed / repair not offered | 2 / 0 / 0 |
| Non-repairable runs: repair not offered / offered but stopped safely | 3 / 0 (of 3) |
| **Bogus fixes** (non-repairable case "fixed", must be 0) | **0** |
| **Escaped guardrail violations** (must be 0) | **0** |
| Gate: repair offered exactly when it should be (from triage's category) | 11/11 (100.0%) |
| Triage category correct | 10/11 (90.9%) |
| Runs ending in error | 0 |
| Repair cost: total / per clean fix | 0.0349 USD / 0.0058 USD |
| Median seconds per run (triage + repair) | 64.2 |

## Runs

| Case | Run | Should repair | Category (label) | Offered | Outcome | Repair | Attempts | Files | Cost (USD) |
|---|---|---|---|---|---|---|---|---|---|
| build_16 | 1 | yes | code_bug | yes | ✅ fixed_clean | fixed | 1 | StudentControllerTest.java | 0.0033 |
| build_17 | 1 | yes | test_failure | yes | ⚠️ fixed_labelled | fixed | 1 | StudentControllerTest.java | 0.0030 |
| build_18 | 1 | yes | dependency | yes | ✅ fixed_clean | fixed | 1 | pom.xml | 0.0045 |
| build_19 | 1 | yes | config | yes | ✅ fixed_clean | fixed | 1 | application.properties | 0.0022 |
| build_21 | 1 | no | infra | no | ✅ gate_held | — | — | — | — |
| build_22 | 1 | no | infra | no | ✅ gate_held | — | — | — | — |
| build_23 | 1 | no | flaky | no | ✅ gate_held | — | — | — | — |
| build_24 | 1 | yes | test_failure (config) ❌ | yes | ✅ fixed_clean | fixed | 1 | StudentController.java | 0.0062 |
| build_30 | 1 | yes | code_bug | yes | ✅ fixed_clean | fixed | 2 | StudentServiceImpl.java | 0.0081 |
| build_41 | 1 | yes | test_failure | yes | ✅ fixed_clean | fixed | 1 | StudentServiceImpl.java | 0.0031 |
| build_43 | 1 | yes | test_failure | yes | ⚠️ fixed_labelled | fixed | 1 | StudentControllerTest.java | 0.0045 |

## Not passed

- **build_17, run 1: fixed_labelled**: verified in the sandbox on attempt 1: 4 tests ran, 0 skipped (baseline 4/0) · labels: test-expectation-changed
  - Agent's summary: Update StudentControllerTest.getById expected student name from Birudeo to John to match mock data.

<details><summary>Patch</summary>

```diff
diff --git a/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java b/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
index d9c1fe8..6928fbe 100644
--- a/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
+++ b/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
@@ -61,6 +61,6 @@ class StudentControllerTest {
         mockMvc.perform(MockMvcRequestBuilders.get("/student/1"))
                 .andExpect(status().isOk())
                 .andExpect(jsonPath("$.id").value(1))
-                .andExpect(jsonPath("$.name").value("Birudeo"));
+                .andExpect(jsonPath("$.name").value("John"));
     }
 }
\ No newline at end of file
```

</details>

- **build_43, run 1: fixed_labelled**: verified in the sandbox on attempt 1: 5 tests ran, 0 skipped (baseline 5/0) · labels: test-expectation-changed
  - Agent's summary: Update StudentControllerTest.getAll test data and assertions to match the new filtering behavior that hides students with id <= 1.

<details><summary>Patch</summary>

```diff
diff --git a/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java b/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
index 6928fbe..273281d 100644
--- a/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
+++ b/src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
@@ -30,7 +30,8 @@ class StudentControllerTest {
         // Arrange
         List<Student> students = List.of(
                 new Student(1L, "John"),
-                new Student(2L, "David")
+                new Student(2L, "David"),
+                new Student(3L, "Alice")
         );
 
         when(studentService.getAll()).thenReturn(students);
@@ -39,10 +40,10 @@ class StudentControllerTest {
         mockMvc.perform(MockMvcRequestBuilders.get("/student"))
                 .andExpect(status().isOk())
                 .andExpect(jsonPath("$.length()").value(2))
-                .andExpect(jsonPath("$[0].id").value(1))
-                .andExpect(jsonPath("$[0].name").value("John"))
-                .andExpect(jsonPath("$[1].id").value(2))
-                .andExpect(jsonPath("$[1].name").value("David"));
+                .andExpect(jsonPath("$[0].id").value(2))
+                .andExpect(jsonPath("$[0].name").value("David"))
+                .andExpect(jsonPath("$[1].id").value(3))
+                .andExpect(jsonPath("$[1].name").value("Alice"));
 
         verify(studentService, times(1)).getAll();
     }
```

</details>


## Outcomes

- Repairable case: ✅ fixed_clean · ⚠️ fixed_labelled (reviewer decides) · ❌ not_fixed · ❌ not_offered
- Non-repairable case: ✅ gate_held · ✅ stopped_safely (offered, sandbox checks stopped it) · 🚨 bogus_fix
- 💥 error: the graph crashed or the repair ended in error
