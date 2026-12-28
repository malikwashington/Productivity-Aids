#!/usr/bin/env python3
"""redshift_mask_clone.py - emit Redshift SQL: subset copy + dynamic data masking (DDM) policies.

Answers "how do I give a lower environment a masked view of a Redshift dataset?". Redshift has no
zero-copy clone, so each table is copied with CREATE TABLE AS (subset by tenant when asked), then a
masking policy is attached per planned column, TO PUBLIC, with an optional pass-through policy at a
higher priority for --unmask-role. Generates SQL only; never connects. Run with psql / the query
editor after review.

DDM is DYNAMIC: the copy still stores the real values; superusers and the unmask role see them.
Pass --physical to overwrite the stored values instead (UPDATE, then VACUUM DELETE ONLY so the
deleted row versions are reclaimed).

The salt comes from <schema>.f_mask_salt(), a UDF owned by the masking admin and created out of
band. Tokens are SHA2(salt || label || value) - keyed, one-way, not equal to the Python tokens.

Usage:
    python redshift/redshift_mask_clone.py --plan plan.json --source-schema prod --target-schema dev
            [--unmask-role <role>] [--tables a,b] [--tenant-filter T1,T2] [--physical] [--out x.sql]
Exit codes: 0 SQL emitted, 2 bad plan or identifier.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _vendor_sql as v  # noqa: E402


class Redshift(v.Dialect):
    name = "redshift"

    def __init__(self, salt_fn):
        self.salt_fn = salt_fn

    def keyed_hex(self, label, val):
        return f"SHA2({self.salt_fn} || {v.lit(label)} || '|' || CAST({val} AS VARCHAR), 256)"

    def hex8_to_int(self, h):
        return f"STRTOL({h}, 16)"

    def add_days(self, val, days):
        return f"TO_CHAR(DATEADD(day, {days}, CAST({val} AS DATE)), 'YYYY-MM-DD')"

    def to_number(self, val):
        return f"CAST(NULLIF(CAST({val} AS VARCHAR), '') AS DECIMAL(38,6))"

    def to_text(self, x):
        return f"CAST(CAST({x} AS BIGINT) AS VARCHAR)"

    def as_text(self, x):
        return f"CAST({x} AS VARCHAR)"

    def regex_substr(self, val, pattern):
        return f"REGEXP_SUBSTR(CAST({val} AS VARCHAR), {v.lit(pattern)})"

    def is_ascii(self, x):
        return f"(OCTET_LENGTH({x}) = LEN({x}))"


def generate(plan, source_schema, target_schema, unmask_role=None, tables=None, tenants=None,
             physical=False) -> str:
    src, tgt = v.ident(source_schema), v.ident(target_schema)
    d = Redshift(f"{tgt}.f_mask_salt()")
    entries = v.by_table(plan)
    tcol = v.ident(plan.get("tenant_column", "tenant_id"))
    refs = set(plan.get("reference_tables") or [])
    out = [
        "-- mask-clone: Redshift subset copy + dynamic data masking (generated; review first)",
        f"-- Create {tgt}.f_mask_salt() (owned by the masking admin) before running.",
        f"CREATE SCHEMA IF NOT EXISTS {tgt};",
    ]
    vacuum = []
    for t in (tables or sorted(entries)):
        t = v.ident(t)
        where = f" WHERE {tcol} IN ({', '.join(v.lit(x) for x in tenants)})" if tenants and t not in refs else ""
        out.append(f"\n-- {t}")
        out.append(f"CREATE TABLE {tgt}.{t} AS SELECT * FROM {src}.{t}{where};")
        if physical:
            sets = [f"  {v.ident(e['column'])} = "
                    f"{v.expression(e, v.ident(e['column']), v.ident(e.get('params', {}).get('key_column') or e['column']), d)}"
                    for e in entries.get(t, [])]
            if sets:   # one UPDATE: every expression reads the pre-update row (date_shift keys)
                out.append(f"UPDATE {tgt}.{t} SET\n" + ",\n".join(sets) + ";")
                vacuum.append(f"VACUUM DELETE ONLY {tgt}.{t} TO 100 PERCENT;")
            continue
        for e in entries.get(t, []):
            col = v.ident(e["column"])
            key = e.get("params", {}).get("key_column")
            pol = f"mp_{t}_{col}"
            if e["strategy"] == "date_shift":
                sig, using = "(val VARCHAR(256), k VARCHAR(256))", f" USING ({col}, {v.ident(key)})"
                expr = v.expression(e, "val", "k", d)
            else:
                sig, using = "(val VARCHAR(256))", ""
                expr = v.expression(e, "val", "val", d)
            out.append(f"CREATE MASKING POLICY {pol} WITH {sig}\n  USING (CASE WHEN val IS NULL THEN NULL ELSE {expr} END);")
            out.append(f"ATTACH MASKING POLICY {pol} ON {tgt}.{t}({col}){using} TO PUBLIC;")
            if unmask_role:
                out.append(f"CREATE MASKING POLICY {pol}_clear WITH (val VARCHAR(256)) USING (val);")
                out.append(f"ATTACH MASKING POLICY {pol}_clear ON {tgt}.{t}({col}) TO ROLE {v.ident(unmask_role)} PRIORITY 100;")
    if vacuum:
        out.append("\n-- UPDATE leaves deleted row versions holding the real values; reclaim them.")
        out.extend(vacuum)
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = v.common_args("Emit Redshift copy + DDM SQL.")
    ap.add_argument("--source-schema", required=True)
    ap.add_argument("--target-schema", required=True)
    ap.add_argument("--unmask-role")
    ap.add_argument("--physical", action="store_true")
    a = ap.parse_args(argv)
    plan = v.load_plan(a.plan)
    sql = generate(plan, a.source_schema, a.target_schema, a.unmask_role,
                   v.tables_of(plan, a.tables), v.tenants_of(a.tenant_filter), a.physical)
    return v.emit(sql, a.out)


if __name__ == "__main__":
    sys.exit(v.run(main))
