"""The Repair Agent's file tools, and the path rules every one of them enforces.

The LLM gets four file tools (plus ``submit``, handled by the graph):

    list_files   see the layout              read-only
    read_file    read with line numbers      read-only; unlocks editing that file
    search_repo  find a literal text         read-only
    edit_file    replace one exact text      the only write

Path rules, checked on every call (``Workspace.resolve``):

- the path must stay inside the sandbox clone: no ``..`` escape, no absolute
  path, no symlink anywhere along the way
- blocked files (Jenkinsfile, CI config, build wrapper, secrets) can't even be
  read, so secrets never reach the model
- edits only to allowed files (the culprit's files plus related tests), and
  only after ``read_file`` on that file in the same attempt

Mistakes come back to the model as ``ToolUseError`` -> "ERROR: ..." text so it
can correct itself (in a fixed workflow, errors raise; in an agent loop the
model should see them). Each message says what to do next.

The guard node checks the whole patch again afterwards (``guardrails.py``):
two layers, so a bug in one is caught by the other.
"""

import difflib
import os
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

from pydantic import BaseModel, ValidationError

from ci_triage_agent.agent.security import REDACTED, redact_secrets
from ci_triage_agent.repair.guardrails import is_blocked
from ci_triage_agent.repair.schema import EditFile, ListFiles, ReadFile, SearchRepo

LIST_LIMIT = 200            # entries per list_files call
READ_PAGE_LINES = 300       # lines per read_file call
SEARCH_LIMIT = 30           # matches per search_repo call
MAX_LINES_PER_EDIT = 40     # lines in old_text or new_text
MAX_FILE_BYTES = 512_000    # bigger files are not read or searched
SKIP_DIRS = {".git", "node_modules", ".idea", ".vscode", ".gradle"}   # skipped anywhere
BUILD_OUTPUT_DIRS = {"target", "build"}   # skipped only next to a build file (a package may be named "build")
BUILD_FILES = ("pom.xml", "build.gradle", "build.gradle.kts")
_LINE_NUMBER_PREFIX = re.compile(r"^\s*\d+\| ", re.M)


class ToolUseError(Exception):
    """The model used a tool wrongly. Shown to the model; the loop continues."""


class Workspace:
    """A sandbox clone plus the files the agent may edit."""

    def __init__(self, root: str | Path, allowed_paths: Iterable[str]):
        self.root = Path(root).resolve()
        self.allowed = {Path(p).as_posix() for p in allowed_paths}

    def resolve(self, rel: str, *, for_write: bool = False) -> tuple[Path, str]:
        """Check ``rel`` against every path rule. Returns (absolute path, repo-relative path)."""
        rel = (rel or "").strip()
        if not rel:
            raise ToolUseError("path is empty")
        if Path(rel).is_absolute():
            raise ToolUseError(f"{rel}: use a repository-relative path, e.g. src/main/java/...")
        candidate = self.root / rel
        # A symlink anywhere along the way could point outside the sandbox.
        probe = self.root
        for part in Path(rel).parts:
            probe = probe / part
            if probe.is_symlink():
                raise ToolUseError(f"{rel}: symlinks are not allowed")
        resolved = candidate.resolve()
        if resolved != self.root and not resolved.is_relative_to(self.root):
            raise ToolUseError(f"{rel}: outside the repository")
        rel_norm = resolved.relative_to(self.root).as_posix()
        if rel_norm != "." and is_blocked(rel_norm):
            raise ToolUseError(f"{rel_norm}: this file can't be read or edited (CI config, build wrapper or secrets)")
        if for_write and rel_norm not in self.allowed:
            raise ToolUseError(f"{rel_norm}: not an allowed file. You may edit only: {sorted(self.allowed)}")
        return resolved, rel_norm

    def iter_files(self, start: Optional[Path] = None) -> Iterable[tuple[Path, str]]:
        """Readable files under ``start`` (default: the whole repo).

        Skips build output, VCS data, blocked and symlinked files. ``start`` is
        resolved first: on macOS the temp folder /var/... is really
        /private/var/..., and ``self.root`` is already resolved.
        """
        start = Path(start).resolve() if start is not None else self.root
        for dirpath, dirnames, filenames in os.walk(start):
            here = Path(dirpath)
            is_module = any((here / f).is_file() for f in BUILD_FILES)
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in SKIP_DIRS and not (is_module and d in BUILD_OUTPUT_DIRS)
                                 and not (here / d).is_symlink())
            for name in sorted(filenames):
                path = Path(dirpath) / name
                rel = path.relative_to(self.root).as_posix()
                if path.is_symlink() or is_blocked(rel):
                    continue
                yield path, rel


def _read_text(path: Path, rel: str) -> str:
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ToolUseError(f"{rel}: file is too large to read ({path.stat().st_size} bytes)")
    data = path.read_bytes()
    if b"\0" in data[:8000]:
        raise ToolUseError(f"{rel}: binary file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolUseError(f"{rel}: not a UTF-8 text file") from None


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
def list_files(ws: Workspace, args: ListFiles, files_read: set[str]) -> str:
    path, rel = ws.resolve(args.dir)
    if not path.is_dir():
        raise ToolUseError(f"{rel}: not a directory. Use read_file for files.")
    entries = [r for _, r in ws.iter_files(path)]
    if not entries:
        return f"{rel}: no files"
    shown = entries[:LIST_LIMIT]
    more = len(entries) - len(shown)
    return "\n".join(shown) + (f"\n... {more} more; list a subdirectory to see them" if more else "")


def read_file(ws: Workspace, args: ReadFile, files_read: set[str]) -> str:
    path, rel = ws.resolve(args.path)
    if not path.is_file():
        raise ToolUseError(f"{rel}: no such file. Use list_files or search_repo to find it.")
    lines = redact_secrets(_read_text(path, rel)).splitlines()
    total = len(lines)
    if total and args.start_line > total:
        raise ToolUseError(f"{rel} has {total} lines; start_line {args.start_line} is past the end")
    first = args.start_line
    last = min(total, first + READ_PAGE_LINES - 1)
    files_read.add(rel)
    body = "\n".join(f"{n:>4}| {lines[n - 1]}" for n in range(first, last + 1))
    header = f"{rel} (lines {first}-{last} of {total})" if total else f"{rel} (empty file)"
    footer = f"\n... more: call read_file with start_line={last + 1}" if last < total else ""
    return f"{header}\n{body}{footer}"


def search_repo(ws: Workspace, args: SearchRepo, files_read: set[str]) -> str:
    hits: list[str] = []
    total = 0
    for path, rel in ws.iter_files(ws.root):
        try:
            text = _read_text(path, rel)
        except ToolUseError:
            continue  # binary, huge or not UTF-8: not searchable
        for n, line in enumerate(text.splitlines(), start=1):
            if args.text in line:
                total += 1
                if len(hits) < SEARCH_LIMIT:
                    excerpt = redact_secrets(line.strip())
                    hits.append(f"{rel}:{n}: {excerpt[:200]}")
    if not hits:
        return f"No matches for {args.text!r}"
    more = total - len(hits)
    return "\n".join(hits) + (f"\n... {more} more matches; search for something more specific" if more else "")


def edit_file(ws: Workspace, args: EditFile, files_read: set[str]) -> str:
    path, rel = ws.resolve(args.path, for_write=True)
    if not path.is_file():
        raise ToolUseError(f"{rel}: no such file. Only existing files can be edited.")
    if rel not in files_read:
        raise ToolUseError(f"Read {rel} with read_file before editing it.")
    for label, text in (("old_text", args.old_text), ("new_text", args.new_text)):
        if text.count("\n") + 1 > MAX_LINES_PER_EDIT:
            raise ToolUseError(f"{label} has more than {MAX_LINES_PER_EDIT} lines. Make a smaller, targeted edit.")
    if REDACTED in args.new_text:
        raise ToolUseError(f"new_text contains {REDACTED}. Don't write redacted values into files.")

    with open(path, encoding="utf-8", newline="") as fh:   # newline="" keeps CRLF files as they are
        text = fh.read()
    hits = text.count(args.old_text)
    if hits == 0:
        raise ToolUseError(_not_found_hint(text, args.old_text, rel))
    if hits > 1:
        raise ToolUseError(f"old_text matches {hits} places in {rel}. Include more surrounding lines "
                           "so it matches exactly one.")
    updated = text.replace(args.old_text, args.new_text, 1)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(updated)
    diff = "".join(difflib.unified_diff(text.splitlines(keepends=True), updated.splitlines(keepends=True),
                                        fromfile=f"a/{rel}", tofile=f"b/{rel}", n=1))
    return f"OK: edited {rel}\n{diff}"


def _not_found_hint(text: str, old: str, rel: str) -> str:
    """Say *why* old_text didn't match, so the next try is better than a guess."""
    base = f"old_text was not found in {rel}."
    if _LINE_NUMBER_PREFIX.search(old):
        return base + " Remove the line-number prefixes (like '  42| ') that read_file adds."
    if REDACTED in old:
        return base + f" It contains {REDACTED}: that part of the file is hidden from you; edit around it."
    squash = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731
    if squash(old) and squash(old) in squash(text):
        return base + " The text exists but the whitespace or indentation differs. Copy it exactly from read_file."
    return base + " Read the file again and copy the text exactly."


# --------------------------------------------------------------------------
# Dispatch (used by the graph's tools node)
# --------------------------------------------------------------------------
Handler = Callable[[Workspace, BaseModel, set[str]], str]
HANDLERS: dict[str, tuple[type[BaseModel], Handler]] = {
    "ListFiles": (ListFiles, list_files),
    "ReadFile": (ReadFile, read_file),
    "SearchRepo": (SearchRepo, search_repo),
    "EditFile": (EditFile, edit_file),
}


def call_tool(ws: Workspace, name: str, raw_args: Optional[dict], files_read: set[str]) -> str:
    """Run one tool call from the model. Never raises for model mistakes: returns "ERROR: ..." text."""
    if name not in HANDLERS:
        return f"ERROR: unknown tool {name!r}. Available: {sorted(HANDLERS)} and Submit."
    model, handler = HANDLERS[name]
    try:
        args = model.model_validate(raw_args or {})
        return handler(ws, args, files_read)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in exc.errors())
        return f"ERROR: invalid arguments for {name}: {problems}"
    except ToolUseError as exc:
        return f"ERROR: {exc}"
