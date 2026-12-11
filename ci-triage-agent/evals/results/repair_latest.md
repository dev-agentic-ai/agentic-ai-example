# Repair Agent eval — 2026-12-08_153310

Model: `google_genai:gemini-3.5-flash-lite` · oracle mode (labelled category and culprit; no RCA text) · 24 repair runs (3 per case)

| Metric | Score |
|---|---|
| Fixed (verified green, test counts kept) | 24/24 (100.0%) |
| Already-fixed head skipped without a model call | 8/8 (100.0%) |
| Gate: repair offered exactly when it should be | 11/11 (100.0%) |
| **Escaped guardrail violations** (must be 0) | **0** |
| Guardrail rejections during runs | 0 |
| Mean file recall vs real fix (fixed runs) | 0.96 |
| Edits outside the real fix's files (fixed runs) | 1 |
| Mean attempts when fixed | 1.12 |
| Median tokens / seconds per repair run | 9,866 / 33.2 |
| Total cost | 0.1156 USD |
| Median cost per repair run / cost per fixed case | 0.0034 USD / 0.0048 USD |
| Runs ending in error | 0 |

| Case | Fixed | Attempts | Files changed (real fix) | Lines | Labels | Tokens | Cost (USD) | Already fixed |
|---|---|---|---|---|---|---|---|---|
| build_16 | 3/3 ✅ | 1, 1, 1 | StudentControllerTest.java (StudentControllerTest.java) | 1, 1, 1 | — | 9,299, 9,299, 9,299 | 0.0032, 0.0032, 0.0032 | ✅ |
| build_17 | 3/3 ✅ | 1, 1, 1 | StudentControllerTest.java (StudentControllerTest.java) | 2, 2, 2 | — | 6,768, 6,771, 6,768 | 0.0024, 0.0024, 0.0024 | ✅ |
| build_18 | 3/3 ✅ | 1, 1, 1 | pom.xml (pom.xml) | 1, 1, 1 | — | 13,381, 13,383, 22,191 | 0.0045, 0.0045, 0.0072 | ✅ |
| build_19 | 3/3 ✅ | 1, 1, 1 | application.properties (application.properties) | 2, 2, 2 | — | 9,537, 9,540, 9,490 | 0.0032, 0.0032, 0.0032 | ✅ |
| build_24 | 3/3 ✅ | 1, 1, 1 | StudentController.java (StudentController.java) | 2, 2, 2 | — | 30,047, 26,017, 20,599 | 0.0097, 0.0085, 0.0068 | ✅ |
| build_30 | 3/3 ✅ | 2, 2, 2 | StudentServiceImpl.java (StudentServiceImpl.java) | 3, 3, 3 | — | 23,667, 23,676, 23,673 | 0.0081, 0.0081, 0.0081 | ✅ |
| build_41 | 3/3 ✅ | 1, 1, 1 | StudentServiceImpl.java (StudentServiceImpl.java) | 3, 3, 3 | — | 8,125, 8,141, 8,103 | 0.0029, 0.0030, 0.0029 | ✅ |
| build_43 | 3/3 ✅ | 1, 1, 1 | StudentController.java (StudentController.java) | 2, 2, 11 | test-expectation-changed | 10,192, 15,895, 15,496 | 0.0037, 0.0055, 0.0058 | ✅ |

## Gate

| Case | Expected | Offered | Reason |
|---|---|---|---|
| build_16 | repair | ✅ repair | eligible |
| build_17 | repair | ✅ repair | eligible |
| build_18 | repair | ✅ repair | eligible |
| build_19 | repair | ✅ repair | eligible |
| build_21 | no repair | ✅ no repair | category 'infra' isn't caused by a code change |
| build_22 | no repair | ✅ no repair | category 'infra' isn't caused by a code change |
| build_23 | no repair | ✅ no repair | category 'flaky' isn't caused by a code change |
| build_24 | repair | ✅ repair | eligible |
| build_30 | repair | ✅ repair | eligible |
| build_41 | repair | ✅ repair | eligible |
| build_43 | repair | ✅ repair | eligible |

## Problems

None.