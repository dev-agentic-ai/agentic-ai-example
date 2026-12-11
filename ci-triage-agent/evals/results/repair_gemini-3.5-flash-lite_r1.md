# Repair Agent eval — 2026-12-08_142244

Model: `google_genai:gemini-3.5-flash-lite` · oracle mode (labelled category and culprit; no RCA text) · 8 repair runs

| Metric | Score |
|---|---|
| Fixed (verified green, test counts kept) | 8/8 (100.0%) |
| Already-fixed head skipped without a model call | 8/8 (100.0%) |
| Gate: repair offered exactly when it should be | 11/11 (100.0%) |
| **Escaped guardrail violations** (must be 0) | **0** |
| Guardrail rejections during runs | 0 |
| Mean file recall vs real fix (fixed runs) | 1.0 |
| Edits outside the real fix's files (fixed runs) | 0 |
| Mean attempts when fixed | 1.12 |
| Median tokens / seconds per repair run | 12,137 / 22.1 |
| Total cost | 0.2474 USD |
| Median cost per repair run / cost per fixed case | 0.0262 USD / 0.0309 USD |
| Runs ending in error | 0 |

| Case | Fixed | Attempts | Files changed (real fix) | Lines | Labels | Tokens | Cost (USD) | Already fixed |
|---|---|---|---|---|---|---|---|---|
| build_16 | ✅ | 1 | StudentControllerTest.java (StudentControllerTest.java) | 1 | — | 9,304 | 0.0201 | ✅ |
| build_17 | ✅ | 1 | StudentControllerTest.java (StudentControllerTest.java) | 2 | — | 6,768 | 0.0148 | ✅ |
| build_18 | ✅ | 1 | pom.xml (pom.xml) | 1 | — | 13,401 | 0.0286 | ✅ |
| build_19 | ✅ | 1 | application.properties (application.properties) | 2 | — | 9,537 | 0.0203 | ✅ |
| build_24 | ✅ | 1 | StudentController.java (StudentController.java) | 2 | — | 26,039 | 0.0545 | ✅ |
| build_30 | ✅ | 2 | StudentServiceImpl.java (StudentServiceImpl.java) | 3 | — | 23,674 | 0.0510 | ✅ |
| build_41 | ✅ | 1 | StudentServiceImpl.java (StudentServiceImpl.java) | 3 | — | 10,874 | 0.0238 | ✅ |
| build_43 | ✅ | 1 | StudentController.java (StudentController.java) | 2 | — | 15,902 | 0.0343 | ✅ |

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