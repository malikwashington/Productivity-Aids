#!/usr/bin/env python3
"""normalize_azure.py - Azure role assignments -> access-review entitlements CSV.

Answers "what does Azure RBAC grant across these scopes, in the shape access_review.py reads?".

Usage:
    python normalize_azure.py --assignments assignments.json [--last-used last_used.json]
                              [--scope-map map.json] [--tenant T] [--env E] [--out entitlements.csv]

Inputs:
    --assignments  output of `az role assignment list --all --include-inherited --output json`
    --last-used    optional JSON {"<principal>": "<ISO timestamp>"}; Azure RBAC itself records no
                   last-used date, so build this from sign-in activity (see commands.md)
    --scope-map    JSON list [{"match": "<subscription id, scope prefix*>", "tenant": "...", "env": "..."}]
    --tenant/--env defaults when no scope-map entry matches

Outputs: CSV with principal,principal_type,role,scope,tenant,env,granted_at,last_used
    principal is principalName (falls back to principalId). principal_type: ServicePrincipal and
    MSI -> service; User and Group -> human (a group is reviewed as the humans in it).
    granted_at is createdOn of the assignment.

Exit codes: 0 written, 2 bad input. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

COLUMNS = ["principal", "principal_type", "role", "scope", "tenant", "env", "granted_at", "last_used"]
SERVICE_TYPES = {"serviceprincipal", "msi", "managedidentity", "application"}


# --- copied helper (each normaliser stands alone) -----------------------------
def map_scope(scope, scope_map, tenant, env):
    for m in scope_map:
        want = str(m.get("match", ""))
        hit = scope.startswith(want[:-1]) if want.endswith("*") else (scope == want or want in scope.split("/"))
        if hit:
            return m.get("tenant", tenant), m.get("env", env)
    return tenant, env


def write_csv(rows, out):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    seen = set()
    for r in sorted(rows, key=lambda r: (r["principal"], r["role"], r["scope"])):
        k = (r["principal"], r["role"], r["scope"], r["tenant"], r["env"])
        if k not in seen:
            seen.add(k)
            w.writerow(r)
    if out:
        Path(out).write_text(buf.getvalue(), encoding="utf-8")
    else:
        sys.stdout.write(buf.getvalue())
    return len(seen)
# ------------------------------------------------------------------------------


def normalize(assignments, last_used, scope_map, tenant, env):
    rows = []
    for a in assignments:
        principal = a.get("principalName") or a.get("principalId") or ""
        role = a.get("roleDefinitionName") or a.get("roleDefinitionId") or ""
        scope = a.get("scope") or ""
        if not principal or not role:
            continue
        ptype = "service" if (a.get("principalType") or "").lower() in SERVICE_TYPES else "human"
        t, e = map_scope(scope, scope_map, tenant, env)
        rows.append({"principal": principal, "principal_type": ptype, "role": role, "scope": scope,
                     "tenant": t, "env": e, "granted_at": a.get("createdOn") or "",
                     "last_used": last_used.get(principal) or last_used.get(a.get("principalId", ""), "")})
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--assignments", required=True)
    p.add_argument("--last-used")
    p.add_argument("--scope-map")
    p.add_argument("--tenant", default="")
    p.add_argument("--env", default="")
    p.add_argument("--out")
    a = p.parse_args(argv)
    try:
        data = json.loads(Path(a.assignments).read_text(encoding="utf-8"))
        lu = json.loads(Path(a.last_used).read_text(encoding="utf-8")) if a.last_used else {}
        smap = json.loads(Path(a.scope_map).read_text(encoding="utf-8")) if a.scope_map else []
        if not isinstance(data, list):
            raise ValueError("assignments must be a JSON list")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    n = write_csv(normalize(data, lu, smap, a.tenant, a.env), a.out)
    print(f"{n} entitlement row(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
