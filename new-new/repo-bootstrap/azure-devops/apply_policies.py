#!/usr/bin/env python3
"""apply_policies.py - apply default-branch policies to an Azure Repos repository with `az repos policy`.

Answers "is the default branch protected the way the governance files say?" on Azure DevOps: minimum
reviewers (reset on push, no self-approval), comment resolution, squash/rebase-only merges (linear
history), a required build (CI) validation, and path-based required reviewers (the CODEOWNERS analog).
Previews every `az` command by default; only --apply runs them.

With any blocking pull-request policy on a branch, direct pushes to it, force pushes included, are
rejected. Revoking the "Force push" permission repo-wide is a separate security-namespace change.

Usage:
    python apply_policies.py --org https://dev.azure.com/<org> --project <project> --repo-id <repo-guid>
                             [--branch main] [--approvers 1] [--build-definition-id 12]
                             [--required-reviewer "/infra/*=<group-id-or-email>"] [--apply]

Exit codes: 0 previewed / applied, 1 an az call failed, 2 bad input.
"""
from __future__ import annotations

import argparse
import shlex
import subprocess
import sys


def build_commands(org, project, repo_id, branch, approvers, build_id, reviewers) -> list:
    common = ["--blocking", "true", "--enabled", "true", "--branch", branch, "--repository-id", repo_id,
              "--org", org, "--project", project]
    cmds = [
        ["az", "repos", "policy", "approver-count", "create", "--minimum-approver-count", str(approvers),
         "--creator-vote-counts", "false", "--allow-downvotes", "false", "--reset-on-source-push", "true"] + common,
        ["az", "repos", "policy", "comment-required", "create"] + common,
        ["az", "repos", "policy", "merge-strategy", "create", "--allow-squash", "true", "--allow-rebase", "true",
         "--allow-no-fast-forward", "false", "--allow-rebase-merge", "false"] + common,
    ]
    if build_id is not None:
        cmds.append(["az", "repos", "policy", "build", "create", "--build-definition-id", str(build_id),
                     "--display-name", "ci", "--queue-on-source-update-only", "false", "--manual-queue-only", "false",
                     "--valid-duration", "720"] + common)
    for spec in reviewers:
        path, _, who = spec.partition("=")
        if not path or not who:
            raise ValueError(f"--required-reviewer must be PATH=REVIEWER, got {spec!r}")
        cmds.append(["az", "repos", "policy", "required-reviewer", "create", "--required-reviewer-ids", who,
                     "--path-filter", path, "--message", f"code owner review for {path}"] + common)
    return cmds


def default_run(argv):
    return subprocess.run(argv, capture_output=True, text=True)


def main(argv=None, run=default_run) -> int:
    ap = argparse.ArgumentParser(description="Apply Azure Repos branch policies (preview by default).")
    ap.add_argument("--org", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--repo-id", required=True)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--approvers", type=int, default=1)
    ap.add_argument("--build-definition-id", type=int)
    ap.add_argument("--required-reviewer", action="append", default=[])
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if not args.org.startswith("https://") or args.approvers < 1:
        print("apply_policies: --org must be an https URL and --approvers >= 1", file=sys.stderr)
        return 2
    try:
        cmds = build_commands(args.org, args.project, args.repo_id, args.branch, args.approvers,
                              args.build_definition_id, args.required_reviewer)
    except ValueError as e:
        print(f"apply_policies: {e}", file=sys.stderr)
        return 2
    for c in cmds:
        print("$ " + " ".join(shlex.quote(a) for a in c))
        if args.apply:
            proc = run(c)
            if proc.returncode != 0:
                print(f"apply_policies: failed: {proc.stderr.strip()}", file=sys.stderr)
                return 1
    print("apply_policies: applied" if args.apply else "apply_policies: preview only; re-run with --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
