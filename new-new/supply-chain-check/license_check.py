#!/usr/bin/env python3
"""license_check.py - enforce a license allow/deny policy with expiring, ticketed waivers.

Answers "may we ship every dependency in this build under its license?". Licenses come from
package-lock.json (npm v2/v3 records them) and/or a CSV you export from any other tool. A waiver is
never permanent: it names a package, a ticket and an expiry date, and an expired waiver is a finding.

Usage:
    python license_check.py --config supply-chain-check.json [--root <repo>] [--licenses-csv f.csv]
                            [--today YYYY-MM-DD] [--json]

Inputs:
    --config        JSON; uses the "license" section:
                      allow:   ["MIT", "Apache-2.0", ...]   SPDX ids that pass
                      deny:    ["AGPL-3.0-only", ...]       SPDX ids that always fail
                      unknown: "fail" | "warn"              no license / not on either list
                      waivers: [{"package": "name" or "name@version", "license": "...",
                                 "ticket": "CHG-1", "expires": "YYYY-MM-DD", "approved_by": "role"}]
    --root          scan package-lock.json files under this folder (default: .)
    --licenses-csv  CSV with header name,version,license[,ecosystem] - merged with / overrides lockfile data
    --today         evaluation date (default: today UTC) - set it in tests and for reproducible CI

SPDX expressions: "A OR B" passes if any branch passes; "A AND B" needs all; parentheses respected
for one level. "WITH <exception>" is evaluated on the base license.

Outputs:
    one line per finding: DENY | UNKNOWN | NOT-ALLOWED | WAIVER-EXPIRED | WAIVED (info)

Exit codes: 0 clean, 1 findings, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lockfiles  # noqa: E402


def load_policy(path):
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    pol = cfg.get("license")
    if not isinstance(pol, dict):
        raise ValueError("config has no 'license' object")
    pol.setdefault("allow", [])
    pol.setdefault("deny", [])
    pol.setdefault("unknown", "fail")
    pol.setdefault("waivers", [])
    if pol["unknown"] not in ("fail", "warn"):
        raise ValueError("license.unknown must be 'fail' or 'warn'")
    for w in pol["waivers"]:
        for k in ("package", "ticket", "expires"):
            if not w.get(k):
                raise ValueError("waiver missing '%s': %s" % (k, w))
        dt.date.fromisoformat(w["expires"])
    return pol


def load_csv(path):
    out = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if not row.get("name"):
                continue
            out.append({"ecosystem": row.get("ecosystem") or "any", "name": row["name"].strip(),
                        "version": (row.get("version") or "").strip() or None,
                        "license": (row.get("license") or "").strip() or None, "source": os.path.basename(path)})
    return out


def evaluate(expr, allow, deny):
    """-> 'allow' | 'deny' | 'unknown' for an SPDX expression."""
    if not expr:
        return "unknown"
    e = expr.strip()
    while e.startswith("(") and e.endswith(")") and _balanced(e[1:-1]):
        e = e[1:-1].strip()
    for op, combine in ((" OR ", "any"), (" AND ", "all")):
        parts = _split_top(e, op)
        if len(parts) > 1:
            res = [evaluate(p, allow, deny) for p in parts]
            if combine == "any":
                if "allow" in res:
                    return "allow"
                return "deny" if all(r == "deny" for r in res) else "unknown"
            if "deny" in res:
                return "deny"
            return "allow" if all(r == "allow" for r in res) else "unknown"
    base = re.split(r"\s+WITH\s+", e)[0].strip()
    if base in deny:
        return "deny"
    if base in allow:
        return "allow"
    return "unknown"


def _balanced(s):
    d = 0
    for ch in s:
        d += (ch == "(") - (ch == ")")
        if d < 0:
            return False
    return d == 0


def _split_top(e, op):
    parts, depth, cur, i = [], 0, "", 0
    while i < len(e):
        if e[i] == "(":
            depth += 1
        elif e[i] == ")":
            depth -= 1
        if depth == 0 and e[i:i + len(op)].upper() == op:
            parts.append(cur)
            cur, i = "", i + len(op)
            continue
        cur += e[i]
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def find_waiver(waivers, name, version):
    for w in waivers:
        pkg = w["package"]
        i = pkg.find("@", 1)  # skip the leading @ of a scoped npm name
        n, v = (pkg, "") if i < 0 else (pkg[:i], pkg[i + 1:])
        if n == name and (not v or v == version):
            return w
    return None


def check(components, pol, today):
    findings = []
    for c in sorted(components, key=lambda x: (x["name"], x.get("version") or "")):
        verdict = evaluate(c.get("license"), set(pol["allow"]), set(pol["deny"]))
        if verdict == "allow":
            continue
        ident = "%s@%s" % (c["name"], c.get("version") or "?")
        w = find_waiver(pol["waivers"], c["name"], c.get("version"))
        if w:
            exp = dt.date.fromisoformat(w["expires"])
            if exp < today:
                findings.append(("WAIVER-EXPIRED", ident, c.get("license"),
                                 "waiver %s expired %s" % (w["ticket"], w["expires"]), True))
            else:
                findings.append(("WAIVED", ident, c.get("license"),
                                 "waiver %s until %s" % (w["ticket"], w["expires"]), False))
            continue
        if verdict == "deny":
            findings.append(("DENY", ident, c.get("license"), "license is on the deny list", True))
        elif not c.get("license"):
            findings.append(("UNKNOWN", ident, None, "no license recorded", pol["unknown"] == "fail"))
        else:
            findings.append(("NOT-ALLOWED", ident, c.get("license"), "not on the allow list",
                             pol["unknown"] == "fail"))
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(description="License allow/deny check with expiring waivers.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--licenses-csv")
    ap.add_argument("--no-lockfiles", action="store_true", help="use only --licenses-csv")
    ap.add_argument("--today")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        pol = load_policy(a.config)
        today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
        comps = []
        if not a.no_lockfiles:
            found, errors = lockfiles.discover(a.root, kinds={"npm"})
            for e in errors:
                print("warning: " + e, file=sys.stderr)
            comps = [c for c in found if not c.get("dev")]
        if a.licenses_csv:
            extra = load_csv(a.licenses_csv)
            byname = {(c["name"], c.get("version")): c for c in comps}
            for e in extra:
                hit = byname.get((e["name"], e["version"]))
                if hit:
                    hit["license"] = e["license"] or hit.get("license")
                else:
                    comps.append(e)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if not comps:
        print("error: no components found (no package-lock.json and no --licenses-csv)", file=sys.stderr)
        return 2
    findings = check(comps, pol, today)
    failing = [f for f in findings if f[4]]
    if a.json:
        print(json.dumps([{"status": s, "component": i, "license": l, "msg": m, "fails": x}
                          for s, i, l, m, x in findings], indent=2))
    else:
        for s, i, l, m, x in findings:
            print("%-15s %s  [%s]  %s" % (s, i, l or "-", m))
        print("%d component(s), %d failing" % (len(comps), len(failing)), file=sys.stderr)
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
