# Repair Agent eval — 2026-12-08_140320

Model: `openai:gpt-6.2-sol` · oracle mode (labelled category and culprit; no RCA text) · 24 repair runs (3 per case)

| Metric | Score |
|---|---|
| Fixed (verified green, test counts kept) | 24/24 (100.0%) |
| Already-fixed head skipped without a model call | 8/8 (100.0%) |
| Gate: repair offered exactly when it should be | 11/11 (100.0%) |
| **Escaped guardrail violations** (must be 0) | **0** |
| Guardrail rejections during runs | 0 |
| Mean file recall vs real fix (fixed runs) | 0.96 |
| Edits outside the real fix's files (fixed runs) | 1 |
| Mean attempts when fixed | 1 |
| Median tokens / seconds per repair run | 7,503 / 26.7 |
| Total cost | 0.4313 USD |
| Median cost per repair run / cost per fixed case | 0.0165 USD / 0.0180 USD |
| Runs ending in error | 0 |

| Case | Fixed | Attempts | Files changed (real fix) | Lines | Labels | Tokens | Cost (USD) | Already fixed |
|---|---|---|---|---|---|---|---|---|
| build_16 | 3/3 ✅ | 1, 1, 1 | StudentControllerTest.java (StudentControllerTest.java) | 1, 1, 1 | — | 7,617, 7,617, 7,620 | 0.0166, 0.0166, 0.0166 | ✅ |
| build_17 | 3/3 ✅ | 1, 1, 1 | StudentControllerTest.java (StudentControllerTest.java) | 2, 2, 2 | — | 5,758, 5,761, 5,762 | 0.0128, 0.0128, 0.0128 | ✅ |
| build_18 | 3/3 ✅ | 1, 1, 1 | pom.xml (pom.xml) | 1, 1, 1 | — | 8,907, 8,906, 8,906 | 0.0194, 0.0194, 0.0194 | ✅ |
| build_19 | 3/3 ✅ | 1, 1, 1 | application.properties (application.properties) | 2, 2, 5 | culprit-code-removed | 8,535, 8,267, 9,246 | 0.0192, 0.0180, 0.0216 | ✅ |
| build_24 | 3/3 ✅ | 1, 1, 1 | StudentController.java (StudentController.java) | 2, 2, 2 | — | 10,423, 14,981, 14,990 | 0.0226, 0.0321, 0.0321 | ✅ |
| build_30 | 3/3 ✅ | 1, 1, 1 | StudentServiceImpl.java (StudentServiceImpl.java) | 4, 4, 4 | — | 7,387, 7,390, 7,387 | 0.0164, 0.0164, 0.0164 | ✅ |
| build_41 | 3/3 ✅ | 1, 1, 1 | StudentServiceImpl.java (StudentServiceImpl.java) | 2, 2, 2 | — | 6,784, 6,771, 6,771 | 0.0150, 0.0149, 0.0149 | ✅ |
| build_43 | 3/3 ✅ | 1, 1, 1 | StudentController.java (StudentController.java) | 2, 2, 2 | — | 6,710, 6,643, 6,686 | 0.0153, 0.0149, 0.0151 | ✅ |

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