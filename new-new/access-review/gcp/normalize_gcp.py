#!/usr/bin/env python3
"""normalize_gcp.py - GCP IAM policy search -> access-review entitlements CSV.

Answers "what does IAM grant across this org / folder / project, in the shape access_review.py reads?".

Usage:
    python normalize_gcp.py --policies policies.json [--last-used last_used.json]
                            [--scope-map map.json] [--tenant T] [--env E] [--out entitlements.csv]
                            [--include-public]

Inputs:
    --policies     output of `gcloud asset search-all-iam-policies --scope=<scope> --format=json`
    --last-used    optional JSON {"<member>": "<ISO timestamp>"}; IAM bindings carry no last-used
                   date, so build this from Policy Intelligence / audit logs (see commands.md)
    --scope-map    JSON list [{"match": "<project id or resource prefix*>", "tenant": "...", "env": "..."}]
    --tenant/--env defaults when no scope-map entry matches

Outputs: CSV with principal,principal_type,role,scope,tenant,env,granted_at,last_used
    principal is the member without its type prefix ("user:a@example.com" -> "a@example.com").
    serviceAccount -> service; user, group, domain, principalSet -> human.
    allUsers / allAuthenticatedUsers are skipped unless --include-public (they are not principals
    anyone can review; flag them with segregation-check instead).
    Conditional bindings get " [cond:<title>]" appended to the role.
    granted_at is empty: IAM bindings record no grant time.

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
PUBLIC = {"allUsers", "allAuthenticatedUsers"}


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


def split_member(member):
    if member in PUBLIC:
        return member, "human"
    kind, _, ident = member.partition(":")
    if not ident:
        return member, "human"
    ident = ident.split("?uid=")[0]
    return ident, "service" if kind == "serviceAccount" else "human"


def normalize(results, last_used, scope_map, tenant, env, include_public=False):
    rows = []
    for res in results:
        scope = res.get("resource") or res.get("project") or ""
        for b in (res.get("policy") or {}).get("bindings") or []:
            role = b.get("role", "")
            cond = (b.get("condition") or {}).get("title")
            if cond:
                role = f"{role} [cond:{cond}]"
            for m in b.get("members") or []:
                if m in PUBLIC and not include_public:
                    continue
                principal, ptype = split_member(m)
                t, e = map_scope(scope, scope_map, tenant, env)
                rows.append({"principal": principal, "principal_type": ptype, "role": role, "scope": scope,
                             "tenant": t, "env": e, "granted_at": "",
                             "last_used": last_used.get(m) or last_used.get(principal, "")})
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--policies", required=True)
    p.add_argument("--last-used")
    p.add_argument("--scope-map")
    p.add_argument("--tenant", default="")
    p.add_argument("--env", default="")
    p.add_argument("--out")
    p.add_argument("--include-public", action="store_true")
    a = p.parse_args(argv)
    try:
        data = json.loads(Path(a.policies).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("results", [])
        lu = json.loads(Path(a.last_used).read_text(encoding="utf-8")) if a.last_used else {}
        smap = json.loads(Path(a.scope_map).read_text(encoding="utf-8")) if a.scope_map else []
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    n = write_csv(normalize(data, lu, smap, a.tenant, a.env, a.include_public), a.out)
    print(f"{n} entitlement row(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
