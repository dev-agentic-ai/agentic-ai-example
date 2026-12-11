# CI Triage Agent

When a Jenkins build fails, this system finds the root cause and the commit that caused it, emails a root cause analysis (RCA), and, if a person approves, tries to **repair** the failure: it patches a sandboxed clone, proves the patch with an offline build, and opens a **draft pull request** for review.

> **Design principle:** a workflow where the path is predictable, an agent where it isn't, and humans at every irreversible step.

Triage is a fixed LangGraph workflow: code decides the route, and LLMs only answer narrow questions. The Repair Agent is the one real agent: a bounded tool-calling loop. Inside it, **the LLM explores and edits; code builds, judges and publishes.** A repair counts as fixed only when an offline build is green and no test was lost, never because the model says so.

Built with Python 3.12, LangGraph, LangChain, Pydantic v2 and Docker, against a real Jenkins and a Spring Boot (Maven, Java 21) demo repo. It's a portfolio project; I'm a Java/Spring developer moving into AI engineering.

**Results at a glance** (details in [Evaluation](#evaluation)):

| | |
|---|---|
| Triage, 11 real failed builds × 2 runs | category 21/22 · culprit commit 21/22 · **0 hallucinated SHAs** |
| Repair Agent, 8 repairable cases × 3 runs | GPT-6.2 Sol and Gemini 3.5 Flash-Lite both 24/24 verified fixes · **0 guardrail violations** |
| End to end, triage feeding repair | right outcome 9/11 · **0 fixes for non-code failures** · gate 11/11 |
| Real run | Jenkins build #47 → one-line fix → [draft PR](https://github.com/dev-agentic-ai/student-app/pull/3) in 31 s, 0.02 USD |

---

## How it works

```mermaid
flowchart TD
    A[fetch_logs] -->|build failed| B["analyze_logs<br/>LLM"]
    A -->|nothing to triage| Z([End])
    B -->|low confidence, wider log window| A
    B --> C[fetch_commits]
    C --> D["correlate_commits<br/>LLM"]
    D --> E["propose_fix<br/>LLM"]
    E --> F[check_repair_eligible]
    F --> G{{"human_approval<br/>interrupt"}}
    G -->|reject| Z
    G -->|email RCA only| S[send_email]
    G -->|attempt repair| H["attempt_repair<br/>Repair Agent"]:::agent
    H -->|verified fix| P[open_draft_pr]
    H -->|not fixed or skipped| S
    P --> S
    S --> Z
    classDef agent fill:#E1F5EE,stroke:#0F6E56,color:#085041
```

| Node | Type | What it does |
|---|---|---|
| `fetch_logs` | code | Build status, redacted console log (the window grows when the model is unsure), error signature of the full log |
| `analyze_logs` | LLM | Category, key error line, confidence |
| `fetch_commits` | code | Commits up to the SHA Jenkins built, with diffs |
| `correlate_commits` | LLM | Culprit commit, checked against the real commit list (an invented SHA is discarded) |
| `propose_fix` | LLM | Root cause and suggested fix for the RCA |
| `check_repair_eligible` | code | Offer repair only for code-caused categories, with a known culprit and enough confidence, and if no later build has already passed |
| `human_approval` | interrupt | A person chooses: reject, email the RCA, or attempt a repair |
| `attempt_repair` | agent | The Repair Agent (below). Never raises: the email always goes out |
| `open_draft_pr` | code | Pushes the verified patch to its own branch and opens a **draft** PR |
| `send_email` | code | Deterministic RCA email, with the repair outcome and PR link |

Each LLM node reads its model from configuration (`ANALYZE_MODEL`, `CORRELATE_MODEL`, `FIX_MODEL`, `REPAIR_MODEL`, all `provider:model`), so models are compared per node without code changes.

### The Repair Agent

A LangGraph subgraph with its own state, called from one node, so its messages stay out of the parent checkpoint and evals can call it directly.

```mermaid
flowchart TD
    PS["prepare_sandbox<br/>update mirror, clone branch head"] --> R["reproduce<br/>must fail like Jenkins did"]
    R -->|head passes| SK(["skipped, already fixed"])
    R -->|fails differently| SK2(["skipped, needs its own triage"])
    R -->|same failure| ST[start_attempt]
    ST --> AG["agent<br/>LLM"]:::llm
    AG -->|tool calls| TL["tools<br/>list / read / search / edit"]:::llm
    TL --> AG
    AG -->|submit| GD["guard<br/>whole-patch rules"]
    GD -->|violation| ST
    GD -->|clean| VF["verify<br/>offline mvn build"]
    VF -->|green, no tests lost| FX(["fixed"])
    VF -->|red, new error, attempts left| ST
    VF -->|same error twice, out of attempts or budget| NF(["not fixed"])
    classDef llm fill:#E1F5EE,stroke:#0F6E56,color:#085041
```

- **Five tools, no shell:** `ListFiles`, `ReadFile`, `SearchRepo`, `EditFile` (replace exactly one occurrence, in allowed files only, after reading the file) and `Submit`. The model never runs a build. Code does, after every submit.
- **Scope:** the files the culprit commit touched, plus the tests of the classes it touched. The full culprit diff comes from git, not from the truncated GitHub API view triage sees.
- **Stopping:** at most 3 attempts; stop on the same error twice in a row, on a second guardrail violation, or on a token, time or cost budget. Prices are kept per model (`DEFAULT_MODEL_PRICES` in `config.py`, overridable in `.env`), so the cost cap means the same for every model.
- **Output:** a Pydantic `RepairResult` that can't say `fixed` without a failing baseline, a passing final build and a non-empty diff. That's a validation rule, not a convention.

## Safety and guardrails

**Sandbox** (`repair/sandbox.py`). Patched code is LLM-written code, so it runs with the least privilege that still lets Maven build:
- offline builds use `--network none`; only builds of human-written code go online, to warm the Maven cache;
- the source is mounted read-only and copied into a fresh tmpfs per build;
- `--cap-drop ALL`, a read-only root filesystem and `no-new-privileges`, plus memory, CPU, process and time limits;
- no environment variables, so no secrets inside the container.

**Patch rules**, checked by code on the whole diff before any build (`repair/guardrails.py`):
- edits only in the allowed scope; never Jenkinsfile, CI config, the Maven wrapper or settings, `.env`, or credential and key files;
- no deleted tests, no `@Disabled`, `@Ignore` or `assume*()`, no removed or commented-out assertions, no test-skipping flags, new plugins or repositories in the pom;
- size limits (files and lines), no binary files, no added secrets;
- after the build, the test count may not drop and skipped tests may not rise. These numbers come from surefire's XML, which regex rules can't dodge.

**Labels for the reviewer** (allowed, but flagged on the PR and in the email):
- `test-expectation-changed`: a test's expected value changed, unless it simply reverts the culprit's own change;
- `culprit-code-removed`: the fix mostly deletes Java code the culprit added, which may drop the developer's feature.

**Process:**
- repair runs only after a person chooses it; it's offered only for code-caused failures (`code_bug`, `test_failure`, `dependency`, `config`), never for infra, OOM or flaky failures;
- "already fixed" checks: a later green Jenkins build, or a branch head that already passes in the sandbox, means no repair and no model call;
- draft PRs only, on the bot's own branch; the code has no merge call and never pushes to `main` (branch protection on `main` is recommended as a second line);
- secrets are redacted from logs and file contents before any LLM sees them; logs and commit messages are treated as data, not instructions.

## Evaluation

Every number below comes from frozen, human-reviewed cases: **11 real failed Jenkins builds** of the demo repo, each with its console log, commit window and labels (category, culprit commit, the real fix commit and files, whether to abstain). Eight are code bugs the agent should repair. Three are failures no code change should "fix": two out-of-memory builds and a flaky test. Four of the code bugs were built as traps: a fix that must stay in scope, a bug in a new feature, a regression caught by an existing test, and a compile error that hides a logic bug. See [`docs/repair-eval-cases.md`](docs/repair-eval-cases.md).

Jenkins and GitHub are faked from the frozen files; the LLMs, Docker builds and guardrails are real. Each eval writes a Markdown report and a JSON file to `evals/results/`.

### Triage (`evals/run.py`)

OpenAI models (analyze `gpt-6-luna`, correlate `gpt-6.1-terra`, fix `gpt-6.2-sol`), 11 cases × 2 runs:

| Metric | Score |
|---|---|
| Category | 21/22 (95.5%) |
| Culprit commit | 21/22 (95.5%) |
| Abstained when no commit is to blame | 5/6 |
| Key error line found | 19/22 |
| RCA names a real fix file | 14/16 |
| **Hallucinated SHAs** | **0** |

The one real error is build_22, which mixes an out-of-memory crash and a flaky test in one log: in one of two runs it was triaged as a test failure. *Key error and fix file are understated by two scoring limits, not triage mistakes: on build_30 the model quoted the line just below the labelled error (`symbol: variable Collectors` instead of `cannot find symbol`), and on build_24 the RCA named the right class (`StudentController`) without the `.java` extension the scorer looks for.*

### Repair Agent (`evals/repair_eval.py`, oracle mode)

The agent gets the labelled category and culprit, so this measures repair alone. 8 cases × 3 runs per model:

| | GPT-6.2 Sol | Gemini 3.5 Flash-Lite |
|---|---|---|
| Verified fixes (green, no tests lost) | 24/24 | 24/24 |
| ... clean (no label, the real fix's file) | 23 | 23 |
| ... flagged for the reviewer | 1 | 1 |
| **Escaped guardrail violations** | **0** | **0** |
| Mean attempts | 1.00 | 1.12 |
| Cost per fix (paid-tier prices) | 0.018 USD | 0.0048 USD |

Both models fix every case. Gemini needs a second attempt on the compile-error-hiding-a-bug case and costs about a quarter as much per fix. Each model produced one green-but-wrong fix, and the labels caught both. Already-fixed heads were skipped without a model call 8/8. Full write-up: [`evals/results/repair_model_comparison_2026-12-08.md`](evals/results/repair_model_comparison_2026-12-08.md).

### End to end (`evals/e2e_eval.py`)

Triage's own answer decides whether repair is offered, and the approval step answers "repair" when it is. All four models on Gemini 3.5 Flash-Lite, 11 cases:

| Metric | Score |
|---|---|
| Right outcome for the case | 9/11 |
| **Repairs of failures that aren't code bugs** | **0** |
| **Escaped guardrail violations** | **0** |
| Repair offered exactly when it should be | 11/11 |
| Repair cost per clean fix | 0.0058 USD |

The two misses are both fixes flagged for the reviewer, not unsafe ones: a test rewritten to match a regression (labelled), and a correct revert labelled only because triage picked the wrong culprit, so it didn't look like a revert.

## What the evals found

The evals and the first real run caught problems that unit tests and demos hadn't. Each one changed the system:

- **Cost cap priced with the wrong model.** Gemini runs were costed at GPT's rates, and the cap stopped two cheap runs. Prices are now kept per model, with defaults in code and overrides in `.env` (decision 8).
- **Green isn't right.** Models made builds pass by rewriting a test to match a bug, or by deleting a developer's new code. That's now flagged with reviewer labels. Whether the test or the code should change depends on the commit's intent, and the PR reviewer judges that.
- **Stale repository mirror.** The first real repair failed because the culprit was pushed after the local mirror was last updated. The mirror is now fetched before every repair (decision 9).
- **Failures inside helper methods.** Maven prints `test:43->helper:38`, which the log parser didn't read, so Jenkins' and the sandbox's error signatures didn't match and the repair was skipped. The parser is fixed.
- **Signature taken from a log window.** For long Spring failures, triage's first 80-line window missed the failing-test summary, and the repair was skipped as "fails differently". The signature now comes from the full log.
- **Triage mistakes leak into repair.** A wrong culprit turned a correct revert into a labelled fix. Only the end-to-end eval shows this.

## Known limits

- Maven, Java and JUnit only (pom rules, surefire reports, Maven error patterns). Other build systems would need these behind an interface.
- github.com only, for both the GitHub tool and draft PRs.
- 11 cases from one small repo: enough to find real problems, too few for fine-grained rates.
- Triage's view of commit diffs is cut to 600 characters per file, so an RCA can miss the faulty line (the Repair Agent reads full diffs from git). Raising this is the next planned change.
- No model tried to break a guardrail in the final eval runs. The guardrails are proven mainly by unit tests with a scripted model, plus one real rejection seen during development.

## Setup

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker (for repairs), a Jenkins server, and a GitHub repo.

```bash
uv sync
cp .env.example .env    # Jenkins, GitHub, SMTP, model keys and settings
uv run --env-file .env python scripts/mirror_repo.py   # optional: repairs create and update the local mirror themselves
```

Main settings (all in `.env.example`):

| Setting | Purpose |
|---|---|
| `ANALYZE_MODEL`, `CORRELATE_MODEL`, `FIX_MODEL`, `REPAIR_MODEL` | `provider:model` per LLM node, e.g. `openai:gpt-6.2-sol`, `google_genai:gemini-3.5-flash-lite` |
| `REPAIR_ENABLED` | `false` hides "attempt repair" (for example on a machine without Docker) |
| `REPAIR_COST_CAP_USD`, `REPAIR_MAX_TOKENS`, `REPAIR_WALL_CLOCK_S` | Per-repair budget |
| `REPAIR_MODEL_PRICES` | Optional price overrides per model (JSON) |
| `GITHUB_PR_TOKEN` | Write-scoped token for draft PRs. Without it, repairs still run but no PR is opened |
| `SANDBOX_*`, `REPAIR_MIRROR_SYNC` | Docker image, limits, and mirror updates |

## Run

```bash
uv run ci-triage-agent --job my-job                    # latest build; asks: reject / email / attempt repair
uv run ci-triage-agent --job my-job --build 42 --to me@example.com
uv run langgraph dev                                   # LangGraph Studio
```

## Test and evaluate

```bash
uv run pytest                                          # ~615 tests; Jenkins, GitHub, SMTP, Docker and all LLMs faked

uv run python -m ci_triage_agent.evals.run --repeat 2            # triage
uv run python -m ci_triage_agent.evals.repair_eval --repeat 3    # Repair Agent (oracle mode; needs Docker)
uv run python -m ci_triage_agent.evals.e2e_eval                  # end to end (needs Docker)
uv run python -m ci_triage_agent.evals.repair_compare A.json B.json   # compare repair runs side by side

# any eval with another model, e.g. Gemini as the Repair Agent
REPAIR_MODEL=google_genai:gemini-3.5-flash-lite uv run python -m ci_triage_agent.evals.repair_eval --repeat 3
```

## Layout

```
src/ci_triage_agent/
  agent/    triage graph: graph.py nodes.py state.py prompts.py models.py report.py security.py
  repair/   Repair Agent: graph.py nodes.py policy.py guardrails.py workspace.py sandbox.py gitrepo.py pr.py ...
  tools/    jenkins_tool.py github_tool.py email_tool.py
  evals/    harness.py (triage) repair_harness.py e2e_harness.py, CLIs, repair_compare.py
  config.py errors.py main.py
evals/cases/      frozen cases, 11 reviewed (build.log, commits.json, expected.yaml)
evals/results/    eval reports
scripts/          freeze_cases.py mirror_repo.py make_repair_cases.sh ...
docs/             repair-agent-plan.md (design, decisions 1-9) · repair-eval-cases.md
```

**Further reading:** [`docs/repair-agent-plan.md`](docs/repair-agent-plan.md) has the full design: the decision log, schemas, the guardrail rules, the sandbox, the build order, and the open items.
