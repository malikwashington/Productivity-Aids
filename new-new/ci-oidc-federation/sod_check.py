#!/usr/bin/env python3
"""sod_check.py - separation-of-duties check over CI deployment-environment protection.

Answers "can one person get a change into production on their own?": reads an export of the
environment protection rules and of group memberships. It fails when a production environment has
no required reviewers, lets the person who triggered the deployment approve it, or names an approver
who also sits in the deployer group. If an approver can also deploy, the approval step proves nothing.

Usage:
    python sod_check.py --export environments.json [--prod-env prod ...] [--format md|json]

Inputs (sod-export.example.json):
    environments   list of environments. Either the normalised shape
                     {"name", "required_reviewers": ["team:prod-approvers", "user:<login>"],
                      "prevent_self_review": true, "deployers": ["team:deployers"],
                      "deployment_branch_policy": {...} | null}
                   or the GitHub API shape (gh api repos/<o>/<r>/environments), whose
                   protection_rules[type=required_reviewers] supply reviewers / prevent_self_review.
    groups         {"team:<slug>": ["<login>", "team:<nested>"]}; nested teams are expanded
    deployers      top-level default deployer principals, used when an env has none
    prod_envs      production environment names (overridden by --prod-env); default prod, production

Findings:
    error  PROD_ENV_MISSING       a named prod env is not in the export (it cannot be protected)
    error  PROD_NO_REVIEWERS      no required reviewers on a prod env
    error  SELF_REVIEW_ALLOWED    prevent_self_review is not true
    error  APPROVER_IS_DEPLOYER   a user who can approve can also deploy
    error  UNKNOWN_GROUP          a reviewer/deployer group has no membership in the export
    warn   SINGLE_APPROVER        only one human can approve (absence or collusion risk)
    warn   NO_BRANCH_POLICY       prod accepts deployments from any branch

Exit codes: 0 no errors, 1 errors, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Set


class InputError(Exception):
    pass


def principal(p: Any) -> str:
    """Normalise a reviewer to 'user:<login>' or 'team:<slug>'."""
    if isinstance(p, str):
        return p if ":" in p else f"user:{p}"
    if isinstance(p, dict) and "reviewer" in p:                     # GitHub API shape
        r = p["reviewer"] or {}
        kind = "team" if str(p.get("type", "")).lower() == "team" else "user"
        return f"{kind}:{r.get('slug') or r.get('login') or r.get('name')}"
    raise InputError(f"unrecognised principal {p!r}")


def normalise_env(env: Dict[str, Any]) -> Dict[str, Any]:
    reviewers = [principal(p) for p in env.get("required_reviewers") or []]
    prevent = env.get("prevent_self_review")
    for rule in env.get("protection_rules") or []:
        if rule.get("type") == "required_reviewers":
            reviewers += [principal(p) for p in rule.get("reviewers") or []]
            prevent = rule.get("prevent_self_review", prevent)
    return {"name": env.get("name"), "reviewers": reviewers, "prevent_self_review": prevent is True,
            "deployers": [principal(p) for p in env.get("deployers") or []],
            "branch_policy": env.get("deployment_branch_policy")}


def expand(members: List[str], groups: Dict[str, List[str]], errors: List[Dict[str, str]], env: str) -> Set[str]:
    users: Set[str] = set()
    seen: Set[str] = set()
    stack = list(members)
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        if p.startswith("user:"):
            users.add(p[5:])
        elif p in groups:
            stack += [m if ":" in m else f"user:{m}" for m in groups[p]]
        else:
            errors.append(item("error", "UNKNOWN_GROUP", env, f"{p} has no membership in the export; "
                                                             "cannot prove who it contains"))
    return users


def item(level: str, code: str, env: str, message: str) -> Dict[str, str]:
    return {"level": level, "code": code, "env": env, "message": message}


def check(export: Dict[str, Any], prod_envs: List[str], explicit: bool = True) -> List[Dict[str, str]]:
    """`explicit` means every name in prod_envs must exist; otherwise at least one must."""
    raw = export.get("environments")
    if not isinstance(raw, list):
        raise InputError("export has no 'environments' list")
    envs = {e["name"]: e for e in (normalise_env(x) for x in raw)}
    groups = {k if ":" in k else f"team:{k}": v for k, v in (export.get("groups") or {}).items()}
    default_deployers = [principal(p) for p in export.get("deployers") or []]
    out: List[Dict[str, str]] = []
    for name in prod_envs:
        env = envs.get(name)
        if env is None:
            if explicit:
                out.append(item("error", "PROD_ENV_MISSING", name, "production environment is not defined, "
                                                                   "so nothing gates deployments to it"))
            continue
        if not env["reviewers"]:
            out.append(item("error", "PROD_NO_REVIEWERS", name, "no required reviewers"))
        if not env["prevent_self_review"]:
            out.append(item("error", "SELF_REVIEW_ALLOWED", name, "the person who triggers a deployment can approve it"))
        approvers = expand(env["reviewers"], groups, out, name)
        deployers = expand(env["deployers"] or default_deployers, groups, out, name)
        both = sorted(approvers & deployers)
        if both:
            out.append(item("error", "APPROVER_IS_DEPLOYER", name,
                            f"{len(both)} user(s) can both approve and deploy: {', '.join(both)}"))
        if env["reviewers"] and len(approvers) == 1:
            out.append(item("warn", "SINGLE_APPROVER", name, "exactly one human can approve"))
        if not env["branch_policy"]:
            out.append(item("warn", "NO_BRANCH_POLICY", name, "deployments are accepted from any branch"))
    if not any(n in envs for n in prod_envs):
        out.append(item("error", "PROD_ENV_MISSING", ",".join(prod_envs), "no production environment in the export"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Separation-of-duties check over CI environments.")
    ap.add_argument("--export", required=True)
    ap.add_argument("--prod-env", action="append")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    a = ap.parse_args(argv)
    try:
        export = json.loads(Path(a.export).read_text(encoding="utf-8-sig"))
        if not isinstance(export, dict):
            raise InputError("export must be a JSON object")
        prod = a.prod_env or export.get("prod_envs") or ["prod", "production"]
        results = check(export, prod, explicit=bool(a.prod_env or export.get("prod_envs")))
    except (OSError, ValueError, InputError, KeyError) as exc:
        print(f"sod_check: {exc}", file=sys.stderr)
        return 2
    errors = [r for r in results if r["level"] == "error"]
    if a.format == "json":
        print(json.dumps({"prod_envs": prod, "results": results}, indent=2))
    else:
        print(f"# Separation of duties\n\nprod envs: {', '.join(prod)}; {len(errors)} error(s), "
              f"{len(results) - len(errors)} warning(s).\n")
        if results:
            print("| Level | Code | Env | Message |\n|---|---|---|---|")
            for r in results:
                print(f"| {r['level']} | {r['code']} | {r['env']} | {r['message']} |")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
