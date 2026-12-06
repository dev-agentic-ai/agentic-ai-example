# CI Triage Agent

A LangGraph workflow that triages failed Jenkins builds. It fetches the console log, classifies the failure, correlates it with recent GitHub commits, proposes a fix, waits for a human to approve, and then emails a root cause analysis (RCA).

## Workflow

```mermaid
flowchart TD
    start([Start]) --> fetch_logs[fetch_logs]
    fetch_logs -->|build_failed| analyze_logs["analyze_logs<br/>LLM"]
    fetch_logs -->|nothing_to_triage| done([End])
    analyze_logs -->|low_confidence| fetch_logs
    analyze_logs -->|confident| fetch_commits[fetch_commits]
    fetch_commits --> correlate_commits["correlate_commits<br/>LLM"]
    correlate_commits --> propose_fix["propose_fix<br/>LLM"]
    propose_fix --> human_approval{{"human_approval<br/>interrupt"}}
    human_approval -->|approved| send_email[send_email]
    human_approval -->|rejected| done
    send_email --> done
```

Fixed steps are plain code nodes. The LLM is used only where reasoning is needed, each node with its own prompt, Pydantic schema and model:

| Node | Type | Output |
|---|---|---|
| `fetch_logs` | code | build status and redacted log (window grows on retry) |
| `analyze_logs` | LLM | category, error line, confidence |
| `fetch_commits` | code | recent commits with changed files and diffs |
| `correlate_commits` | LLM | culprit SHA (validated against real commits), reasoning |
| `propose_fix` | LLM | root cause, suggested fix, optional patch |
| `human_approval` | interrupt | approve or reject |
| `send_email` | code | deterministic RCA email, sent once |

## Design notes

- **Secrets are redacted** from logs before any LLM sees them (`agent/security.py`).
- **Untrusted input:** logs and commit messages are treated as data in the prompts. The model's culprit SHA is checked against the real commit list, and a made-up SHA is discarded.
- **Humans stay in the loop:** nothing is emailed until `human_approval` is approved.
- **Models are configuration.** Each LLM node reads `provider:model` from the environment (`ANALYZE_MODEL`, `CORRELATE_MODEL`, `FIX_MODEL`), so comparing tiers or providers per node needs no code change.
- **Tools raise** (`errors.py`) instead of returning error strings, so a Jenkins outage can't turn into an RCA email.

## Setup

```bash
uv sync
cp .env.example .env   # then fill in the values
```

## Run

```bash
uv run ci-triage-agent --job my-job                      # latest build, asks for approval
uv run ci-triage-agent --job my-job --build 42 --repo owner/repo
uv run ci-triage-agent --job my-job --auto-approve       # skip the review prompt
uv run langgraph dev                                     # LangGraph Studio (see langgraph.json)
```

## Test

```bash
uv run pytest
```

Tests fake Jenkins, GitHub, SMTP and all three LLMs, so they need no credentials and never send mail.

## Layout

```
src/ci_triage_agent/
  agent/   graph.py  nodes.py  models.py  prompts.py  schema_type.py  state.py  security.py  report.py
  tools/   jenkins_tool.py  github_tool.py  email_tool.py
  config.py  errors.py  main.py
```
