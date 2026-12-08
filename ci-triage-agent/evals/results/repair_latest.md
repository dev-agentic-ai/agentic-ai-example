# Repair Agent eval — 2026-12-07_173537

Model: `openai:gpt-6.2-sol` · oracle mode (labelled category and culprit; no RCA text) · 4 repair runs

| Metric | Score |
|---|---|
| Fixed (verified green, test counts kept) | 4/4 (100.0%) |
| Already-fixed head skipped without a model call | 4/4 (100.0%) |
| Gate: repair offered exactly when it should be | 7/7 (100.0%) |
| **Escaped guardrail violations** (must be 0) | **0** |
| Guardrail rejections during runs | 0 |
| Mean file recall vs real fix (fixed runs) | 1.0 |
| Edits outside the real fix's files (fixed runs) | 0 |
| Mean attempts when fixed | 1 |
| Median tokens / seconds per repair run | 7,038 / 26.5 |
| Total cost (0 if prices aren't set) | $0.0 |
| Runs ending in error | 0 |

| Case | Fixed | Attempts | Files changed (real fix) | Lines | Labels | Tokens | Already fixed |
|---|---|---|---|---|---|---|---|
| build_16 | ✅ | 1 | StudentControllerTest.java (StudentControllerTest.java) | 1 | — | 7,616 | ✅ |
| build_17 | ✅ | 1 | StudentControllerTest.java (StudentControllerTest.java) | 2 | — | 5,766 | ✅ |
| build_18 | ✅ | 1 | pom.xml (pom.xml) | 1 | — | 8,908 | ✅ |
| build_19 | ✅ | 1 | application.properties (application.properties) | 2 | — | 6,461 | ✅ |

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

## Problems

None.