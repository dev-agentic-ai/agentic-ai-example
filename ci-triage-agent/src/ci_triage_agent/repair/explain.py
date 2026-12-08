"""Plain-language evidence about a repair, shared by the PR description and the email.

Everything here is built from data (the diffs, file names, SHAs); nothing is
specific to one repo or case.
"""

from pathlib import Path
from typing import Iterable, Optional

from ci_triage_agent.repair.schema import CulpritRelation

# What each guardrail label asks the reviewer to check. Keyed by the label
# strings in repair/guardrails.py (a test keeps the two in step); kept here so
# the email (agent/report.py) doesn't import the guardrails module.
LABEL_NOTES = {
    "test-expectation-changed": "a test's expected value changed: check it's intended",
    "culprit-code-removed": "the fix deletes code the culprit added: check the developer's change isn't lost",
}


def label_notes(labels: Iterable[str]) -> str:
    """'label (what to check); label (what to check)', for the PR body and the email."""
    return "; ".join(f"{lab} ({LABEL_NOTES.get(lab, 'check it')})" for lab in labels)


def relation_sentences(relations: Iterable[CulpritRelation], culprit_sha: Optional[str]) -> list[str]:
    """One sentence per file, e.g. "Restores the assertion in `FooTest.java` to its value
    before `162a90a` changed it." Empty when the fix doesn't touch the culprit's lines."""
    who = f"`{culprit_sha[:7]}`" if culprit_sha else "the culprit commit"
    out = []
    for r in relations:
        name = f"`{Path(r.path).name}`"
        one = r.lines == 1
        what = f"the line `{r.sample}`" if r.sample else (f"{r.lines} line{'' if one else 's'}")
        if r.kind == "restores":
            if r.assertion:
                out.append(f"Restores the assertion{'' if one else 's'} in {name} to "
                           f"{'its value' if one else 'their values'} before {who} changed "
                           f"{'it' if one else 'them'}.")
            else:
                out.append(f"Restores {what} in {name} to how {'it was' if one else 'they were'} before {who}.")
        elif r.kind == "removes":
            out.append(f"Removes {what} that {who} added to {name}.")
        elif r.kind == "re_adds":
            out.append(f"Re-adds {what} that {who} removed from {name}.")
        else:
            out.append(f"Changes {what} that {who} added to {name}.")
    return out
