#!/usr/bin/env python3
"""apply_ruleset.py - apply the default-branch ruleset (and squash/rebase-only merge settings) to a
GitHub repository through the approved `gh` CLI.

Answers "is the default branch actually protected the way the governance files say?": required
reviews, code-owner review, required status checks, no force push, no deletion, linear history.
Previews the exact `gh api` calls and body by default; only --apply runs them. Re-running is safe:
an existing ruleset with the same name is updated (PUT), not duplicated.

Usage:
    python apply_ruleset.py --repo <owner>/<repo> [--ruleset ruleset.json] [--check ci --check scan]
                            [--approvals 2] [--no-merge-settings] [--apply]

Inputs:
    --repo        owner/name
    --ruleset     ruleset JSON (default: ruleset.json beside this script)
    --check       required status check context (repeatable; replaces the file's list)
    --approvals   required approving review count (overrides the file)
    --apply       run the calls (needs `gh auth status` to be logged in with admin on the repo)

Exit codes: 0 previewed / applied, 1 a gh call failed, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MERGE_SETTINGS = {"allow_merge_commit": False, "allow_squash_merge": True, "allow_rebase_merge": True,
                  "delete_branch_on_merge": True}


def load_ruleset(path: Path, checks: list, approvals) -> dict:
    rs = json.loads(path.read_text(encoding="utf-8"))
    for rule in rs.get("rules", []):
        if rule["type"] == "required_status_checks" and checks:
            rule["parameters"]["required_status_checks"] = [{"context": c} for c in checks]
        if rule["type"] == "pull_request" and approvals is not None:
            rule["parameters"]["required_approving_review_count"] = int(approvals)
    return rs


def build_calls(repo: str, ruleset: dict, existing_id, merge_settings: bool) -> list:
    """[(argv, stdin_json_or_None)] - the gh calls, in order."""
    body = json.dumps(ruleset, indent=2)
    if existing_id is None:
        calls = [(["gh", "api", "--method", "POST", f"repos/{repo}/rulesets", "--input", "-"], body)]
    else:
        calls = [(["gh", "api", "--method", "PUT", f"repos/{repo}/rulesets/{existing_id}", "--input", "-"], body)]
    if merge_settings:
        calls.append((["gh", "api", "--method", "PATCH", f"repos/{repo}", "--input", "-"],
                      json.dumps(MERGE_SETTINGS, indent=2)))
    return calls


def find_existing(repo: str, name: str, run) -> object:
    proc = run(["gh", "api", f"repos/{repo}/rulesets"], None)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "gh api repos/.../rulesets failed")
    for rs in json.loads(proc.stdout or "[]"):
        if rs.get("name") == name:
            return rs.get("id")
    return None


def default_run(argv, stdin):
    return subprocess.run(argv, input=stdin, capture_output=True, text=True)


def main(argv=None, run=default_run) -> int:
    ap = argparse.ArgumentParser(description="Apply the default-branch ruleset with gh (preview by default).")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--ruleset", default=str(HERE / "ruleset.json"))
    ap.add_argument("--check", action="append", default=[])
    ap.add_argument("--approvals", type=int)
    ap.add_argument("--no-merge-settings", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        print("apply_ruleset: --repo must be owner/name", file=sys.stderr)
        return 2
    try:
        ruleset = load_ruleset(Path(args.ruleset), args.check, args.approvals)
    except (OSError, ValueError, KeyError) as e:
        print(f"apply_ruleset: cannot load ruleset: {e}", file=sys.stderr)
        return 2
    existing = None
    if args.apply:
        try:
            existing = find_existing(args.repo, ruleset["name"], run)
        except (RuntimeError, ValueError) as e:
            print(f"apply_ruleset: {e}", file=sys.stderr)
            return 1
    calls = build_calls(args.repo, ruleset, existing, not args.no_merge_settings)
    for argv_, body in calls:
        print("$ " + " ".join(argv_))
        if body and not args.apply:
            print(body)
        if args.apply:
            proc = run(argv_, body)
            if proc.returncode != 0:
                print(f"apply_ruleset: failed: {proc.stderr.strip()}", file=sys.stderr)
                return 1
    print("apply_ruleset: applied" if args.apply else "apply_ruleset: preview only; re-run with --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
