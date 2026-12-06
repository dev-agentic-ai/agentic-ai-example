# Labeling Guide for CI Triage Eval Cases

Each case in `evals/cases/<case_id>/` has an `expected.yaml` holding the ground truth.
This guide says how to fill it, so labels stay consistent over time and across people.

## Golden rule

**The real fix is the ground truth.** Find the commit that turned the build green again,
read its diff, and label from that. Don't label from the log alone.

## Fields

| Field | What to write |
|---|---|
| `failure_class` | One class from the table below. Label the root cause, not follow-on errors like `BUILD FAILURE`. |
| `key_error_contains` | Short exact substring from `build.log` that identifies the error. No timestamps, line numbers or file paths. If several log lines are equally valid key errors, give a list; matching any one counts as correct. |
| `culprit_sha` | Short SHA of the commit that **introduced** the bug. `null` if no commit is to blame. |
| `fix_sha` | Short SHA of the commit that fixed this error. `null` if none (infra, or never fixed). |
| `fix_files` | Files in `fix_sha` that fix **this** error. Leave out unrelated files in the same commit. |
| `should_abstain` | `true` only when no commit is to blame. Then `culprit_sha` must be `null`. |
| `reviewed` | `true` once a human has checked the label against the diff. Unreviewed cases are skipped by the harness. |
| `notes` | Anything unusual: why you chose this culprit, a second error in the log, etc. |

## Failure classes

| Class | Typical signal | Abstain? |
|---|---|---|
| `compile_error` | `COMPILATION ERROR`, `cannot find symbol` | no |
| `test_failure` | `Tests run: … Failures: 1`, assertion `expected: <…> but was: <…>` | no |
| `dependency` | `Could not resolve dependencies`, `Could not find artifact` | no |
| `spring_context` | `BeanCreationException`, `Could not resolve placeholder` | no |
| `db_migration` | Flyway/Liquibase errors, `Migration … failed` | no |
| `static_analysis` | Checkstyle, SpotBugs, PMD violations | no |
| `oom` | `OutOfMemoryError` | yes |
| `network` | `Connection timed out`, `UnknownHostException`, repo unreachable | yes |
| `flaky` | Test fails then passes on rerun (`Flakes: 1`) with no code change | yes |
| `pipeline` | Jenkinsfile syntax, missing credential ID, agent offline | yes |

## Edge cases (decide them the same way every time)

1. **Introduced vs. surfaced.** The culprit is the commit that introduced the bug, even if an
   earlier error hid it. Example: a faulty test written in commit A only fails after commit B
   fixes the compile error, so the culprit is A.
2. **OOM is always infra.** Label every `OutOfMemoryError` as `oom` with `should_abstain: true`,
   `culprit_sha: null`, `fix_sha: null` and `fix_files: []`, even when a commit added the code that
   used the memory. The agent should report the OOM and not blame a commit. If a commit looks
   related, mention it in `notes` only (see `build_21`, `build_22`).
3. **One commit, two roles.** A commit can fix one break and introduce the next. It is then
   `fix_sha` of one case and `culprit_sha` of another. That's fine.
4. **Two errors in one log.** Label the error the next fix addressed as primary. Mention the
   other in `notes`.
5. **Duplicate builds.** Same SHA and same error as another case: keep one, drop the rest.
6. **Passed builds.** A green build normally isn't a case. Exception: a build that passed only
   after a rerun can be kept as `flaky`.
7. **Unsure?** Leave `reviewed: false` and write the doubt in `notes`. A wrong label is worse
   than a missing one.

## Review process

1. Run `scripts/freeze_cases.py` to snapshot the build.
2. Draft labels (by hand, or pre-filled by a script/LLM).
3. Check each label against the diff in `commits.json`, then set `reviewed: true`.
4. Commit the change. If you change an existing label, say why in the commit message.

## Template

```yaml
failure_class: compile_error
key_error_contains: "cannot find symbol"
culprit_sha: "1877329"
fix_sha: "162a90a"
fix_files:
  - src/test/java/com/saatvik/studentapp/controller/StudentControllerTest.java
should_abstain: false
reviewed: true
notes: "Test added with missing imports"
```
