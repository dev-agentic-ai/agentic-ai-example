import argparse
import logging
import sys
import uuid
from typing import Optional

from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from ci_triage_agent.agent.graph import build_graph
from ci_triage_agent.agent.nodes import FAILED_STATUSES
from ci_triage_agent.config import PROJECT_ROOT


def configure_logging(verbose: bool = False) -> None:
    """Configure console logging and keep noisy HTTP SDKs quiet."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    if not verbose:
        for name in ("urllib3", "httpx", "github", "httpcore", "openai"):
            logging.getLogger(name).setLevel(logging.WARNING)


MAX_PROMPTS = 3
REPAIR_CHOICES = {"r": "reject", "reject": "reject", "e": "email", "email": "email",
                  "a": "repair", "repair": "repair"}
EMAIL_CHOICES = {"y": "email", "yes": "email", "n": "reject", "no": "reject"}


def _ask_for_approval(review: dict) -> dict:
    """Show the proposed RCA and ask a person what to do (terminal only).

    Returns the resume value: {"action": "reject" | "email" | "repair"}.
    "Attempt repair" is offered only when the graph says it's eligible.
    """
    print("\n" + "=" * 60)
    print("REVIEW REQUIRED BEFORE EMAILING")
    print("=" * 60)
    print(f"Job:        {review['job']} #{review['build']}")
    print(f"Category:   {review['category']}")
    print(f"Culprit:    {review['culprit_sha'] or 'none identified'}")
    print(f"Root cause: {review['root_cause']}")
    print(f"Fix:        {review['suggested_fix']}")
    if review["needs_human_review"]:
        print("Note:       the model flagged this fix as uncertain.")
    repair_offered = "repair" in review.get("actions", [])
    if repair_offered:
        print("Repair:     available (sandboxed fix attempt, verified by a build; nothing is pushed)")
    elif review.get("repair_eligible_reason"):
        print(f"Repair:     not offered ({review['repair_eligible_reason']})")

    if not sys.stdin.isatty():
        print("\nNon-interactive session: rejecting. Use --auto-approve to send without review.")
        return {"action": "reject"}
    if repair_offered:
        question = "\n[r]eject / [e]mail RCA only / [a]ttempt repair, then email? [r/e/a] "
        choices = REPAIR_CHOICES
    else:
        question = "\nSend this RCA email? [y/n] "
        choices = EMAIL_CHOICES
    for _ in range(MAX_PROMPTS):
        answer = input(question).strip().lower()
        if answer in choices:
            return {"action": choices[answer]}
        print(f"Please answer one of: {', '.join(sorted(k for k in choices if len(k) == 1))}.")
    print("No valid answer; rejecting.")
    return {"action": "reject"}


def run_triage(
    job_name: str,
    build_number: Optional[int] = None,
    repo_name: Optional[str] = None,
    recipient_email: Optional[str] = None,
    auto_approve: bool = False,
) -> dict:
    """Run the triage graph, pausing for approval, and return the final state."""
    app = build_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": f"{job_name}-{build_number or 'latest'}-{uuid.uuid4().hex[:8]}"}}

    payload: object = {
        "job_name": job_name,
        "build_number": build_number,
        "repo_name": repo_name,
        "recipient_email": recipient_email,
    }

    print(f"\n{'=' * 60}\nTriage: {job_name} #{build_number or 'latest'}\n{'=' * 60}")

    while True:
        review = None
        for update in app.stream(payload, config, stream_mode="updates"):
            if "__interrupt__" in update:
                review = update["__interrupt__"][0].value
                continue
            for node_name in update:
                print(f"[done] {node_name}")

        if review is None:
            break
        decision = {"action": "email"} if auto_approve else _ask_for_approval(review)  # never auto-repair
        payload = Command(resume=decision)

    state = app.get_state(config).values
    _print_summary(state)
    return state


def _print_summary(state: dict) -> None:
    print(f"\n{'=' * 60}\nResult\n{'=' * 60}")
    status = state.get("build_status")
    if status not in FAILED_STATUSES:
        print(f"Build #{state.get('build_number')} is {status}. Nothing to triage; no email sent.")
        return
    print(f"Build #{state.get('build_number')} ({status}), category: {state['analysis']['category']}")
    print(f"Root cause: {state['fix']['root_cause']}")
    repair = state.get("repair_result")
    if repair:
        print(f"Repair: {repair['status']} ({repair['reason']})")
        if repair.get("files_changed"):
            print(f"        changed: {', '.join(repair['files_changed'])}")
        pr = state.get("pr") or {}
        if pr.get("url"):
            print(f"        draft PR: {pr['url']}")
        elif repair.get("status") == "fixed":
            print(f"        no PR: {pr.get('skipped') or pr.get('error') or 'GITHUB_PR_TOKEN is not set'}")
    if state.get("email_sent"):
        print("RCA email sent.")
    else:
        print("RCA email NOT sent (rejected).")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Triage a failed Jenkins build and email an RCA.")
    parser.add_argument("--job", dest="job_name", required=True, help="Jenkins job name")
    parser.add_argument("--build", dest="build_number", type=int, help="Build number (default: latest)")
    parser.add_argument("--repo", dest="repo_name", help="GitHub repo 'owner/repo' (default: GITHUB_DEFAULT_REPO)")
    parser.add_argument("--to", dest="recipient_email", help="Override alert recipient email")
    parser.add_argument("--auto-approve", action="store_true", help="Send the email without asking for review")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable DEBUG logging")
    return parser.parse_args()


def main() -> None:
    # Export .env into the process environment so LangSmith tracing
    # (LANGSMITH_TRACING / _API_KEY / _PROJECT / _ENDPOINT) picks it up.
    # Settings reads .env itself but does not set os.environ.
    load_dotenv(PROJECT_ROOT / ".env")
    args = parse_args()
    configure_logging(verbose=args.verbose)
    try:
        run_triage(
            job_name=args.job_name,
            build_number=args.build_number,
            repo_name=args.repo_name,
            recipient_email=args.recipient_email,
            auto_approve=args.auto_approve,
        )
    except KeyboardInterrupt:
        print("\nTriage interrupted by user.", file=sys.stderr)
        sys.exit(130)
    except Exception:
        logging.getLogger(__name__).exception("Fatal error during CI triage run")
        sys.exit(1)


if __name__ == "__main__":
    main()
