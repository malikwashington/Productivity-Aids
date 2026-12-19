#!/usr/bin/env python3
"""normalize_aws.py - AWS IAM export -> access-review entitlements CSV.

Answers "what does IAM in this account grant, in the shape access_review.py reads?".

Usage:
    python normalize_aws.py --auth-details auth.json [--credential-report report.csv]
                            [--scope-map map.json] [--tenant T] [--env E] [--out entitlements.csv]
                            [--include-service-linked]

Inputs:
    --auth-details       output of `aws iam get-account-authorization-details --output json`
    --credential-report  decoded CSV from `aws iam get-credential-report` (optional; gives user
                         last-used dates and tells key-only users apart from humans)
    --scope-map          JSON list [{"match": "<account id or prefix*>", "tenant": "...", "env": "..."}]
    --tenant / --env     defaults when no scope-map entry matches

Outputs: CSV with principal,principal_type,role,scope,tenant,env,granted_at,last_used
    One row per (principal, policy). Group-inherited policies appear as "<policy> via group:<g>".
    principal_type: users are human unless the credential report shows no console password and an
    active access key (-> service). Roles are service unless they are SSO / federated (-> human).
    granted_at is the principal's CreateDate: IAM does not record when a policy was attached.

Exit codes: 0 written, 2 bad input. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.parse
from pathlib import Path

COLUMNS = ["principal", "principal_type", "role", "scope", "tenant", "env", "granted_at", "last_used"]
NO_DATE = {"", "N/A", "no_information", "not_supported"}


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


def account_of(arn):
    parts = arn.split(":")
    return parts[4] if len(parts) > 4 else ""


def trust_doc(raw):
    if isinstance(raw, str):
        try:
            return json.loads(urllib.parse.unquote(raw))
        except ValueError:
            return {}
    return raw or {}


def is_human_role(role):
    if role.get("RoleName", "").startswith("AWSReservedSSO_"):
        return True
    stmts = trust_doc(role.get("AssumeRolePolicyDocument")).get("Statement") or []
    if isinstance(stmts, dict):
        stmts = [stmts]
    for s in stmts:
        p = s.get("Principal") or {}
        if isinstance(p, dict) and "Federated" in p:
            return True
    return False


def policy_names(d, inline_key):
    names = [p.get("PolicyName", "") for p in d.get("AttachedManagedPolicies") or []]
    names += [p.get("PolicyName", "") for p in d.get(inline_key) or []]
    return [n for n in names if n]


def latest(dates):
    good = sorted(d for d in dates if d and d not in NO_DATE)
    return good[-1] if good else ""


def read_report(path):
    if not path:
        return {}
    text = Path(path).read_text(encoding="utf-8-sig")
    return {r["user"]: r for r in csv.DictReader(io.StringIO(text))}


def normalize(auth, report, scope_map, tenant, env, include_service_linked=False):
    groups = {g["GroupName"]: policy_names(g, "GroupPolicyList") for g in auth.get("GroupDetailList") or []}
    rows = []

    def add(principal, ptype, role, arn, created, last_used):
        scope = account_of(arn)
        t, e = map_scope(scope, scope_map, tenant, env)
        rows.append({"principal": principal, "principal_type": ptype, "role": role, "scope": scope,
                     "tenant": t, "env": e, "granted_at": created or "", "last_used": last_used or ""})

    for u in auth.get("UserDetailList") or []:
        rep = report.get(u["UserName"], {})
        ptype = "human"
        if rep and rep.get("password_enabled") == "false" and "true" in (rep.get("access_key_1_active"), rep.get("access_key_2_active")):
            ptype = "service"
        lu = latest([rep.get("password_last_used"), rep.get("access_key_1_last_used_date"), rep.get("access_key_2_last_used_date")])
        for pol in policy_names(u, "UserPolicyList"):
            add(u["Arn"], ptype, pol, u["Arn"], u.get("CreateDate"), lu)
        for g in u.get("GroupList") or []:
            for pol in groups.get(g, []):
                add(u["Arn"], ptype, f"{pol} via group:{g}", u["Arn"], u.get("CreateDate"), lu)

    for r in auth.get("RoleDetailList") or []:
        if not include_service_linked and r.get("Path", "/").startswith("/aws-service-role/"):
            continue
        ptype = "human" if is_human_role(r) else "service"
        lu = (r.get("RoleLastUsed") or {}).get("LastUsedDate", "")
        for pol in policy_names(r, "RolePolicyList"):
            add(r["Arn"], ptype, pol, r["Arn"], r.get("CreateDate"), lu)
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--auth-details", required=True)
    p.add_argument("--credential-report")
    p.add_argument("--scope-map")
    p.add_argument("--tenant", default="")
    p.add_argument("--env", default="")
    p.add_argument("--out")
    p.add_argument("--include-service-linked", action="store_true")
    a = p.parse_args(argv)
    try:
        auth = json.loads(Path(a.auth_details).read_text(encoding="utf-8"))
        report = read_report(a.credential_report)
        smap = json.loads(Path(a.scope_map).read_text(encoding="utf-8")) if a.scope_map else []
    except (OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    n = write_csv(normalize(auth, report, smap, a.tenant, a.env, a.include_service_linked), a.out)
    print(f"{n} entitlement row(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
