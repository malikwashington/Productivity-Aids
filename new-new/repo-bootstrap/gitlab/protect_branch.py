#!/usr/bin/env python3
"""protect_branch.py - protect a GitLab project's default branch through the approved `glab api` CLI.

Answers "is the default branch protected the way the governance files say?" on GitLab: no direct
push, merge by maintainers only, no force push, code-owner approval, a minimum approval rule,
fast-forward merges only (linear history), and merge only when the pipeline passed and discussions
are resolved. Previews every call by default; only --apply runs them.

Re-protecting replaces the existing protection: the branch is unprotected and protected again in
consecutive calls, so run it in a quiet window.

Usage:
    python protect_branch.py --project <group%2Frepo | numeric-id> [--branch main] [--approvals 1] [--apply]

Notes: code_owner_approval_required and approval rules need a GitLab tier that supports them; on
lower tiers those calls fail and the script stops (nothing after them runs).

Exit codes: 0 previewed / applied, 1 a glab call failed, 2 bad input.
"""
from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys
from urllib.parse import quote


def build_calls(project: str, branch: str, approvals: int) -> list:
    """[(argv, tolerate_failure)]."""
    pid = project if project.isdigit() or "%2F" in project else quote(project, safe="")
    b = quote(branch, safe="")
    return [
        (["glab", "api", "--method", "DELETE", f"projects/{pid}/protected_branches/{b}"], True),  # 404 if new
        (["glab", "api", "--method", "POST", f"projects/{pid}/protected_branches",
          "-f", f"name={branch}", "-F", "push_access_level=0", "-F", "merge_access_level=40",
          "-F", "allow_force_push=false", "-F", "code_owner_approval_required=true"], False),
        (["glab", "api", "--method", "PUT", f"projects/{pid}",
          "-f", "merge_method=ff", "-F", "only_allow_merge_if_pipeline_succeeds=true",
          "-F", "only_allow_merge_if_all_discussions_are_resolved=true",
          "-F", "remove_source_branch_after_merge=true"], False),
        (["glab", "api", "--method", "POST", f"projects/{pid}/approval_rules",
          "-f", "name=default", "-F", f"approvals_required={approvals}"], False),
    ]


def default_run(argv):
    return subprocess.run(argv, capture_output=True, text=True)


def main(argv=None, run=default_run) -> int:
    ap = argparse.ArgumentParser(description="Protect a GitLab branch with glab api (preview by default).")
    ap.add_argument("--project", required=True)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--approvals", type=int, default=1)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if args.approvals < 1 or not re.fullmatch(r"[\w./%-]+", args.project):
        print("protect_branch: bad --project or --approvals", file=sys.stderr)
        return 2
    for argv_, tolerate in build_calls(args.project, args.branch, args.approvals):
        print("$ " + " ".join(shlex.quote(a) for a in argv_))
        if args.apply:
            proc = run(argv_)
            if proc.returncode != 0 and not tolerate:
                print(f"protect_branch: failed: {proc.stderr.strip()}", file=sys.stderr)
                return 1
    print("protect_branch: applied" if args.apply else "protect_branch: preview only; re-run with --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
