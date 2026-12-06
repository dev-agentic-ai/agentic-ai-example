#!/usr/bin/env python3
"""
freeze_cases.py - snapshot failed Jenkins builds into eval cases.

For each row in a CSV manifest it writes:

    evals/cases/<case_id>/
        build.log        full Jenkins console output
        commits.json     last N commits up to the built SHA, with diffs
        meta.json        build URL, result, timestamp, SHA (for traceability)
        expected.yaml    label skeleton - fill in by hand (never overwritten)

Stdlib only; uses truststore or certifi for HTTPS certificates when installed.

Usage:
    export JENKINS_USER=you
    export JENKINS_TOKEN=xxxx          # or JENKINS_API_TOKEN; Jenkins > your user > Configure > API Token
    export GITHUB_TOKEN=ghp_xxxx       # read access to the repo is enough
    python freeze_cases.py cases.csv --repo your-org/demo-spring-app

Manifest (cases.csv) columns:
    case_id,build_url,failure_class,sha
    compile_01,http://localhost:8080/job/demo/job/eval%252Fcompile-01/3/,compile_error,
    oom_01,http://localhost:8080/job/demo/job/eval%252Foom-01/1/,oom,

    - build_url: copy it straight from the browser (avoids job-name encoding issues)
    - failure_class: optional, pre-fills expected.yaml
    - sha: optional, overrides the SHA read from Jenkins
"""

import argparse
import base64
import csv
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAX_PATCH_CHARS = 20_000  # per file; keeps fixtures a sane size

SECRET_PATTERNS = {
    "AWS access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "GitHub token": re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    "Bearer token": re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]{20,}"),
    "Private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "password=": re.compile(r"(?i)(password|passwd|pwd|secret)\s*[=:]\s*\S{4,}"),
    "JDBC URL with creds": re.compile(r"jdbc:\w+://[^\s]*:[^\s@]+@"),
}


# ---------- HTTP helpers ----------

def _ssl_context():
    """Trust store for HTTPS. On macOS, uv/python.org builds often can't find
    system CAs, so prefer: SSL_CERT_FILE > OS keychain (truststore) > certifi."""
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        pass
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


SSL_CTX = _ssl_context()


def http_get(url, headers=None, as_json=True):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} for {url}") from None
    return json.loads(body) if as_json else body


def jenkins_headers():
    user = os.environ.get("JENKINS_USER")
    token = os.environ.get("JENKINS_TOKEN") or os.environ.get("JENKINS_API_TOKEN")
    if not (user and token):
        print("warning: JENKINS_USER / JENKINS_TOKEN (or JENKINS_API_TOKEN) not set - calling Jenkins without auth")
        return {}
    cred = base64.b64encode(f"{user}:{token}".encode()).decode()
    return {"Authorization": f"Basic {cred}"}


def github_headers():
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GITHUB_TOKEN"):
        h["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    return h


# ---------- Jenkins ----------

def fetch_build(build_url):
    base = build_url.rstrip("/") + "/"
    info = http_get(base + "api/json", jenkins_headers())
    log = http_get(base + "consoleText", jenkins_headers(), as_json=False)
    return info, log


def sha_from_build(info):
    for action in info.get("actions") or []:
        if not action:
            continue
        rev = action.get("lastBuiltRevision")
        if rev and rev.get("SHA1"):
            return rev["SHA1"]
    return None


# ---------- GitHub ----------

def fetch_commits(repo, sha, n):
    api = f"https://api.github.com/repos/{repo}"
    listing = http_get(f"{api}/commits?sha={sha}&per_page={n}", github_headers())
    commits = []
    for c in listing:
        detail = http_get(f"{api}/commits/{c['sha']}", github_headers())
        files = []
        for f in detail.get("files", []):
            patch = f.get("patch") or ""
            truncated = len(patch) > MAX_PATCH_CHARS
            files.append({
                "filename": f["filename"],
                "status": f["status"],
                "additions": f["additions"],
                "deletions": f["deletions"],
                "patch": patch[:MAX_PATCH_CHARS],
                "patch_truncated": truncated or (f.get("patch") is None and f["changes"] > 0),
            })
        commits.append({
            "sha": detail["sha"],
            "short_sha": detail["sha"][:7],
            "author": detail["commit"]["author"]["name"],
            "date": detail["commit"]["author"]["date"],
            "message": detail["commit"]["message"],
            "files": files,
        })
    return commits  # newest first, commits[0] is the built SHA


# ---------- checks & output ----------

def scan_secrets(text):
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pat in SECRET_PATTERNS.items():
            if pat.search(line):
                hits.append((lineno, name))
    return hits


def expected_skeleton(case_id, failure_class, commits):
    shas = "\n".join(f"#   {c['short_sha']}  {c['message'].splitlines()[0][:70]}" for c in commits)
    return f"""# Labels for {case_id} - fill in by hand. This file is never overwritten.
failure_class: {failure_class or "TODO"}   # compile_error | test_failure | dependency | spring_context | db_migration | static_analysis | oom | network | flaky | pipeline
key_error_contains: "TODO"   # short exact substring from build.log
culprit_sha: TODO            # short SHA from the list below, or null for infra cases
should_abstain: TODO         # true for oom / network / flaky / pipeline
fix_files: []                # e.g. [src/main/java/com/acme/UserService.java]
notes: ""

# Commits in this case's window (newest first):
{shas}
"""


def freeze_case(row, repo, out_dir, n, force):
    case_id = row["case_id"].strip()
    case_dir = out_dir / case_id
    if case_dir.exists() and (case_dir / "build.log").exists() and not force:
        print(f"[skip] {case_id}: already frozen (use --force to refresh logs/commits)")
        return True
    case_dir.mkdir(parents=True, exist_ok=True)

    info, log = fetch_build(row["build_url"])
    sha = (row.get("sha") or "").strip() or sha_from_build(info)
    if not sha:
        print(f"[fail] {case_id}: no SHA found in Jenkins build data - add it to the 'sha' column")
        return False

    commits = fetch_commits(repo, sha, n)

    (case_dir / "build.log").write_text(log, encoding="utf-8")
    (case_dir / "commits.json").write_text(json.dumps(commits, indent=2), encoding="utf-8")
    (case_dir / "meta.json").write_text(json.dumps({
        "case_id": case_id,
        "build_url": row["build_url"],
        "result": info.get("result"),
        "timestamp_ms": info.get("timestamp"),
        "duration_ms": info.get("duration"),
        "built_sha": sha,
        "repo": repo,
        "window_size": len(commits),
    }, indent=2), encoding="utf-8")

    expected = case_dir / "expected.yaml"
    if not expected.exists():
        expected.write_text(expected_skeleton(case_id, row.get("failure_class", "").strip(), commits),
                            encoding="utf-8")

    status = info.get("result")
    warn = "" if status in ("FAILURE", "UNSTABLE") else f"  (warning: build result is {status})"
    print(f"[ok]   {case_id}: {len(log.splitlines())} log lines, {len(commits)} commits{warn}")

    hits = scan_secrets(log) + [
        (f"commits.json:{c['short_sha']}", name)
        for c in commits for f in c["files"] for _, name in scan_secrets(f["patch"])
    ]
    for where, name in hits[:10]:
        print(f"       ! possible {name} at line {where} - review before committing")
    if len(hits) > 10:
        print(f"       ! ...and {len(hits) - 10} more")
    return True


def main():
    ap = argparse.ArgumentParser(description="Freeze failed Jenkins builds into eval cases.")
    ap.add_argument("manifest", help="CSV with case_id,build_url[,failure_class,sha]")
    ap.add_argument("--repo", required=True, help="GitHub repo as owner/name")
    ap.add_argument("--out", default="evals/cases", help="output folder (default evals/cases)")
    ap.add_argument("--commits", type=int, default=10, help="commits per window (default 10)")
    ap.add_argument("--force", action="store_true", help="re-fetch logs/commits (labels kept)")
    args = ap.parse_args()

    out_dir = Path(args.out)
    with open(args.manifest, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("case_id", "").strip()]

    ok = 0
    for row in rows:
        try:
            ok += freeze_case(row, args.repo, out_dir, args.commits, args.force)
        except Exception as e:  # keep going; one bad build shouldn't stop the batch
            print(f"[fail] {row['case_id']}: {e}")
    print(f"\n{ok}/{len(rows)} cases frozen in {out_dir}/ - now fill in each expected.yaml")
    sys.exit(0 if ok == len(rows) else 1)


if __name__ == "__main__":
    main()
