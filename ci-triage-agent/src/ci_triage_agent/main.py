import argparse
import logging
import sys
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from ci_triage_agent.agent.graph import graph
from ci_triage_agent.agent.state import AgentState


def configure_logging(verbose: bool = False) -> None:
    """Configure structured console logging while keeping noisy HTTP SDKs quiet."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # Suppress verbose HTTP/urllib3 logs unless --verbose is passed
    if not verbose:
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("github").setLevel(logging.WARNING)


def _extract_text(content: Any) -> str:
    """Safely normalize Gemini message content (string or multimodal content blocks)."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(parts).strip()
    return str(content).strip()


def run_triage(
    goal: str,
    job_name: str | None = None,
    build_number: int | None = None,
    repo_name: str | None = None,
    recipient_email: str | None = None,
) -> str:
    """Stream graph execution updates and return the final assistant response."""
    initial_state: AgentState = {
        "messages": [HumanMessage(content=goal)],
        "job_name": job_name,
        "build_number": build_number,
        "repo_name": repo_name,
        "recipient_email": recipient_email,
    }

    print(f"\n{'=' * 60}")
    print(f"Goal: {goal}")
    print(f"{'=' * 60}\n")

    final_response = ""

    # stream_mode="updates" emits {node_name: state_delta} after every node execution
    for step in graph.stream(initial_state, stream_mode="updates"):
        for node_name, node_output in step.items():
            messages = node_output.get("messages", [])
            for msg in messages:
                if isinstance(msg, AIMessage):
                    if msg.tool_calls:
                        for tc in msg.tool_calls:
                            print(f"[Agent -> Tool] Calling '{tc['name']}' with args: {tc['args']}")
                    else:
                        text = _extract_text(msg.content)
                        if text:
                            final_response = text
                elif isinstance(msg, ToolMessage):
                    preview = msg.content.splitlines()[0] if msg.content else "[empty]"
                    status = "ERROR" if "Error" in preview else "OK"
                    print(f"[Tool -> Agent] '{msg.name}' ({status}): {preview}")

    print(f"\n{'=' * 60}")
    print("Final Triage Summary:")
    print(f"{'=' * 60}\n")
    print(final_response)
    return final_response


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the LangGraph + Gemini CI Triage Agent."
    )
    parser.add_argument(
        "goal",
        nargs="?",
        default="CI build is failing with a 500 error. Investigate logs, check recent commits, and email the root cause.",
        help="Natural-language incident goal or prompt for the agent.",
    )
    parser.add_argument("--job", dest="job_name", help="Target Jenkins job name")
    parser.add_argument("--build", dest="build_number", type=int, help="Specific Jenkins build number")
    parser.add_argument("--repo", dest="repo_name", help="Target GitHub repository (owner/repo)")
    parser.add_argument("--to", dest="recipient_email", help="Override alert recipient email")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable DEBUG-level SDK logging"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    configure_logging(verbose=args.verbose)

    try:
        run_triage(
            goal=args.goal,
            job_name=args.job_name,
            build_number=args.build_number,
            repo_name=args.repo_name,
            recipient_email=args.recipient_email,
        )
    except KeyboardInterrupt:
        print("\nTriage interrupted by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        logging.getLogger(__name__).exception("Fatal error during CI triage run")
        sys.exit(1)


if __name__ == "__main__":
    main()