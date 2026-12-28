#!/usr/bin/env python3
"""snowflake_mask_clone.py - emit Snowflake SQL: zero-copy clone, then masking-policy DDL.

Answers "how do I stand up a masked lower-environment database in Snowflake in minutes?". A
zero-copy clone is instant and costs nothing until it diverges - but it holds the SAME data as the
source the moment it exists. So the generated script, in one run:
    1. clones the database and sets its Time Travel retention to 0 (deleted rows must not linger);
    2. deletes rows of non-approved tenants (--tenant-filter);
    3. creates one masking policy per planned column and attaches it.
Generates SQL only; never connects. Review it, then run it with the approved client (snowsql).

Masking policies are DYNAMIC: the value is still stored and a role named in --unmask-role sees it.
For a copy that must not contain real values at all, pass --physical: the policies become UPDATE
statements that overwrite the stored values.

The salt comes from a SECURE function <schema>.MASK_SALT() that the masking admin creates out of
band; it never appears here. Tokens are SHA2(salt || label || value) - keyed and one-way, but not
equal to mask_clone.py's Python HMAC tokens.

Policies are declared over STRING. For a DATE/NUMBER column, change the policy signature and the
RETURNS type to the column's type (Snowflake requires them to match), or cast in a view.

Usage:
    python snowflake/snowflake_mask_clone.py --plan plan.json --source-db PROD_DB --target-db DEV_DB
            [--schema PUBLIC] [--unmask-role <role>] [--tables a,b] [--tenant-filter T1,T2]
            [--physical] [--out clone.sql]
Exit codes: 0 SQL emitted, 2 bad plan or identifier.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _vendor_sql as v  # noqa: E402


class Snowflake(v.Dialect):
    name = "snowflake"

    def __init__(self, salt_fn):
        self.salt_fn = salt_fn

    def keyed_hex(self, label, val):
        return f"SHA2({self.salt_fn} || {v.lit(label)} || '|' || TO_VARCHAR({val}), 256)"

    def hex8_to_int(self, h):
        return f"TO_NUMBER({h}, 'XXXXXXXX')"

    def add_days(self, val, days):
        return f"TO_VARCHAR(DATEADD(day, {days}, TRY_TO_DATE(TO_VARCHAR({val}))), 'YYYY-MM-DD')"

    def to_number(self, val):
        return f"TRY_TO_NUMBER(TO_VARCHAR({val}))"

    def as_text(self, x):
        return f"TO_VARCHAR({x})"

    def regex_substr(self, val, pattern):
        return f"REGEXP_SUBSTR(TO_VARCHAR({val}), {v.lit(pattern)})"

    def is_ascii(self, x):
        return f"(OCTET_LENGTH({x}) = LENGTH({x}))"


def generate(plan, source_db, target_db, schema="PUBLIC", unmask_role=None, tables=None,
             tenants=None, physical=False) -> str:
    src, tgt, sch = v.ident(source_db), v.ident(target_db), v.ident(schema)
    d = Snowflake(f"{tgt}.{sch}.MASK_SALT()")
    entries = v.by_table(plan)
    tcol = v.ident(plan.get("tenant_column", "tenant_id"))
    refs = set(plan.get("reference_tables") or [])
    out = [
        "-- mask-clone: Snowflake zero-copy clone + masking (generated; review before running)",
        "-- The clone holds REAL data until the masking below runs: run this whole script in one",
        "-- deploy, and grant nothing on the clone until it has finished.",
        f"CREATE DATABASE {tgt} CLONE {src};",
        "-- Time Travel on the clone would keep deleted and pre-update rows recoverable.",
        f"ALTER DATABASE {tgt} SET DATA_RETENTION_TIME_IN_DAYS = 0;",
        "-- Privileges on child objects are cloned with them: review grants before handing it over.",
    ]
    if not physical:
        out.append(f"-- Create {tgt}.{sch}.MASK_SALT() as a SECURE function before this script runs.")
    for t in (tables or sorted(entries)):
        t = v.ident(t)
        fq = f"{tgt}.{sch}.{t}"
        out.append(f"\n-- {t}")
        if tenants and t not in refs:
            out.append(f"DELETE FROM {fq} WHERE {tcol} NOT IN ({', '.join(v.lit(x) for x in tenants)});")
        if physical:
            sets = [f"  {v.ident(e['column'])} = "
                    f"{v.expression(e, v.ident(e['column']), v.ident(e.get('params', {}).get('key_column') or e['column']), d)}"
                    for e in entries.get(t, [])]
            if sets:   # one UPDATE: every expression reads the pre-update row (date_shift keys)
                out.append(f"UPDATE {fq} SET\n" + ",\n".join(sets) + ";")
            continue
        for e in entries.get(t, []):
            col = v.ident(e["column"])
            key = e.get("params", {}).get("key_column")
            pol = f"{tgt}.{sch}.MP_{t.upper()}_{col.upper()}"
            if e["strategy"] == "date_shift":
                sig, using = "(val STRING, k STRING)", f" USING ({col}, {v.ident(key)})"
                expr = v.expression(e, "val", "k", d)
            else:
                sig, using = "(val STRING)", ""
                expr = v.expression(e, "val", "val", d)
            guard = (f"WHEN IS_ROLE_IN_SESSION({v.lit(unmask_role)}) THEN val "
                     if unmask_role else "")
            out.append(f"CREATE OR REPLACE MASKING POLICY {pol} AS {sig} RETURNS STRING ->\n"
                       f"  CASE {guard}WHEN val IS NULL THEN NULL ELSE {expr} END;")
            out.append(f"ALTER TABLE {fq} MODIFY COLUMN {col} SET MASKING POLICY {pol}{using};")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = v.common_args("Emit Snowflake clone + masking SQL.")
    ap.add_argument("--source-db", required=True)
    ap.add_argument("--target-db", required=True)
    ap.add_argument("--schema", default="PUBLIC")
    ap.add_argument("--unmask-role")
    ap.add_argument("--physical", action="store_true", help="overwrite stored values instead of policies")
    a = ap.parse_args(argv)
    plan = v.load_plan(a.plan)
    sql = generate(plan, a.source_db, a.target_db, a.schema, a.unmask_role,
                   v.tables_of(plan, a.tables), v.tenants_of(a.tenant_filter), a.physical)
    return v.emit(sql, a.out)


if __name__ == "__main__":
    sys.exit(v.run(main))
