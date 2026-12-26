#!/usr/bin/env python3
"""databricks_mask_clone.py - emit Databricks SQL: shallow clone + Unity Catalog column masks.

Answers "how do I stand up a masked lower-environment copy in a lakehouse quickly?". Generates SQL
only; never connects. Review it, then run it with the approved client (databricks CLI / SQL editor).

Per table:
    no tenant filter   CREATE TABLE <tgt> SHALLOW CLONE <src>      (metadata only, instant)
    tenant filter      CREATE TABLE <tgt> AS SELECT * FROM <src> WHERE tenant IN (...)
                       (a shallow clone cannot drop rows, so subsetting needs a real copy)
    then, per planned column, a SQL UDF and ALTER TABLE ... ALTER COLUMN ... SET MASK.

Caveats the comments in the output repeat:
  - A shallow clone READS THE SOURCE'S FILES. Column masks apply to queries through Unity Catalog;
    anyone with direct access to the source storage path sees real values. VACUUM on the source can
    also break the clone. For a copy that must hold no real values, use --physical (CTAS with the
    mask expressions applied, no mask functions).
  - The salt is secret('<scope>', '<key>'): put it in a secret scope, never in this file.
  - Tokens are sha2(salt || label || value): keyed and one-way, not equal to the Python tokens.

Usage:
    python databricks/databricks_mask_clone.py --plan plan.json --source cat.prod --target cat.dev
            [--unmask-group <group>] [--secret-scope mask --secret-key salt]
            [--tables a,b] [--tenant-filter T1,T2] [--physical] [--out clone.sql]
Exit codes: 0 SQL emitted, 2 bad plan or identifier.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _vendor_sql as v  # noqa: E402


class Databricks(v.Dialect):
    name = "databricks"

    def __init__(self, salt):
        self.salt = salt

    def keyed_hex(self, label, val):
        return f"sha2({self.salt} || {v.lit(label)} || '|' || CAST({val} AS STRING), 256)"

    def hex8_to_int(self, h):
        return f"CAST(conv({h}, 16, 10) AS BIGINT)"

    def add_days(self, val, days):
        return f"date_format(date_add(to_date(CAST({val} AS STRING)), {days}), 'yyyy-MM-dd')"

    def to_number(self, val):
        return f"try_cast({val} AS DOUBLE)"

    def to_text(self, x):
        return f"CAST(CAST({x} AS BIGINT) AS STRING)"

    def as_text(self, x):
        return f"CAST({x} AS STRING)"

    def regex_substr(self, val, pattern):
        return f"regexp_extract(CAST({val} AS STRING), {v.lit(pattern)}, 0)"

    def is_ascii(self, x):
        return f"(octet_length({x}) = char_length({x}))"


def generate(plan, source, target, unmask_group=None, scope="mask", key="salt", tables=None,
             tenants=None, physical=False) -> str:
    src, tgt = v.ident(source), v.ident(target)
    d = Databricks(f"secret({v.lit(scope)}, {v.lit(key)})")
    entries = v.by_table(plan)
    tcol = v.ident(plan.get("tenant_column", "tenant_id"))
    refs = set(plan.get("reference_tables") or [])
    out = [
        "-- mask-clone: Databricks clone + Unity Catalog column masks (generated; review first)",
        f"-- Salt: secret({v.lit(scope)}, {v.lit(key)}) - create it in a secret scope, never in a file.",
    ]
    for t in (tables or sorted(entries)):
        t = v.ident(t)
        s_fq, t_fq = f"{src}.{t}", f"{tgt}.{t}"
        filt = tenants and t not in refs
        where = f" WHERE {tcol} IN ({', '.join(v.lit(x) for x in tenants)})" if filt else ""
        out.append(f"\n-- {t}")
        cols = entries.get(t, [])
        if physical:
            sets = {e["column"]: e for e in cols}
            out.append(f"CREATE TABLE {t_fq} AS SELECT * FROM {s_fq}{where};")
            parts = [f"  {v.ident(c)} = {v.expression(e, v.ident(c), v.ident(e.get('params', {}).get('key_column') or c), d)}"
                     for c, e in sets.items()]
            if parts:  # one UPDATE: every expression reads the pre-update row (date_shift keys)
                out.append(f"UPDATE {t_fq} SET\n" + ",\n".join(parts) + ";")
            if sets:
                out.append("-- Delta keeps the pre-update files for time travel: purge them.")
                out.append(f"ALTER TABLE {t_fq} SET TBLPROPERTIES ('delta.deletedFileRetentionDuration' = 'interval 0 hours');")
                out.append(f"VACUUM {t_fq} RETAIN 0 HOURS;  -- needs spark.databricks.delta.retentionDurationCheck.enabled=false")
            continue
        if filt:
            out.append(f"CREATE TABLE {t_fq} AS SELECT * FROM {s_fq}{where};")
        else:
            out.append("-- SHALLOW CLONE reads the source's files: masks apply through Unity Catalog only.")
            out.append(f"CREATE TABLE {t_fq} SHALLOW CLONE {s_fq};")
        for e in cols:
            col = v.ident(e["column"])
            fn = f"{tgt}.mask_{t}_{col}"
            keycol = e.get("params", {}).get("key_column")
            if e["strategy"] == "date_shift":
                sig, using = "(val STRING, k STRING)", f" USING COLUMNS ({v.ident(keycol)})"
                expr = v.expression(e, "val", "k", d)
            else:
                sig, using = "(val STRING)", ""
                expr = v.expression(e, "val", "val", d)
            guard = f"WHEN is_account_group_member({v.lit(unmask_group)}) THEN val " if unmask_group else ""
            out.append(f"CREATE OR REPLACE FUNCTION {fn}{sig} RETURNS STRING\n"
                       f"  RETURN CASE {guard}WHEN val IS NULL THEN NULL ELSE {expr} END;")
            out.append(f"ALTER TABLE {t_fq} ALTER COLUMN {col} SET MASK {fn}{using};")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = v.common_args("Emit Databricks clone + column-mask SQL.")
    ap.add_argument("--source", required=True, help="catalog.schema of the source")
    ap.add_argument("--target", required=True, help="catalog.schema of the target")
    ap.add_argument("--unmask-group")
    ap.add_argument("--secret-scope", default="mask")
    ap.add_argument("--secret-key", default="salt")
    ap.add_argument("--physical", action="store_true")
    a = ap.parse_args(argv)
    plan = v.load_plan(a.plan)
    sql = generate(plan, a.source, a.target, a.unmask_group, a.secret_scope, a.secret_key,
                   v.tables_of(plan, a.tables), v.tenants_of(a.tenant_filter), a.physical)
    return v.emit(sql, a.out)


if __name__ == "__main__":
    sys.exit(v.run(main))
