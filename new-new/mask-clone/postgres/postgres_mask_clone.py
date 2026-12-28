#!/usr/bin/env python3
"""postgres_mask_clone.py - emit Postgres SQL that makes a PHYSICALLY masked copy from a plan.

Answers "how do I run the mask-clone plan inside Postgres without pulling rows out?". Generates
SQL only; it never connects. Review it, then run it with psql.

Shape, per table:
    CREATE TABLE <target>.<t> AS SELECT * FROM <source>.<t> [WHERE tenant IN (...)];
    UPDATE <target>.<t> SET <col> = <mask expr>, ...;
    VACUUM FULL <target>.<t>;      -- UPDATE leaves the old row versions (real values) on disk

Tokens use pgcrypto hmac() over label || chr(31) || value with the key from
current_setting('mask.key'), which reproduces mask_clone.py's Python tokens exactly, so in-warehouse
and Python-masked tables join. Set the key in the session (`SET mask.key = ...` typed or piped from a
vault), never in the file. preserve and fake kind digits have no faithful SQL form and are refused
(exit 2); mask those columns with mask_clone.py run.

Usage:
    python postgres/postgres_mask_clone.py --plan plan.json --source-schema prod --target-schema dev
                                           [--tables a,b] [--tenant-filter T1,T2] [--out clone.sql]
Exit codes: 0 SQL emitted, 2 bad plan or identifier.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _vendor_sql as v  # noqa: E402


class Postgres(v.Dialect):
    name = "postgres"

    def keyed_hex(self, label, val):
        return (f"encode(hmac(convert_to({v.lit(label)} || chr(31) || ({val})::text, 'UTF8'), "
                f"convert_to(current_setting('mask.key'), 'UTF8'), 'sha256'), 'hex')")

    def hex8_to_int(self, h):
        return f"('x' || lpad({h}, 16, '0'))::bit(64)::bigint"

    def add_days(self, val, days):
        return f"to_char(({val})::date + {days}, 'YYYY-MM-DD')"

    def to_number(self, val):
        return f"NULLIF(({val})::text, '')::numeric"

    def as_text(self, x):
        return f"({x})::text"

    def regex_substr(self, val, pattern):
        # substring(... from) returns the first parenthesised group: wrap the whole pattern in one.
        return f"substring(({val})::text from {v.lit('(' + pattern + ')')})"


def generate(plan, source_schema, target_schema, tables=None, tenants=None) -> str:
    d = Postgres()
    src, tgt = v.ident(source_schema), v.ident(target_schema)
    entries = v.by_table(plan)
    tcol = v.ident(plan.get("tenant_column", "tenant_id"))
    refs = set(plan.get("reference_tables") or [])
    out = [
        "-- mask-clone: Postgres physical masked copy (generated; review before running)",
        "-- Requires pgcrypto. Set the key in the session first, never in this file:",
        "--   SET mask.key = '<from the vault, typed or piped>';",
        "-- Tokenized columns must be text-typed in the target: CTAS keeps the source types, so",
        "-- ALTER a numeric key column to text before the UPDATE if it is tokenized.",
        "-- The single UPDATE per table reads the pre-update row, so date_shift keys are the raw keys.",
        "CREATE EXTENSION IF NOT EXISTS pgcrypto;",
        f"CREATE SCHEMA IF NOT EXISTS {tgt};",
        "BEGIN;",
    ]
    vacuum = []
    for t in (tables or sorted(entries)):
        t = v.ident(t)
        where = ""
        if tenants and t not in refs:
            where = f" WHERE {tcol} IN ({', '.join(v.lit(x) for x in tenants)})"
        out.append(f"\n-- {t}")
        out.append(f"CREATE TABLE {tgt}.{t} AS SELECT * FROM {src}.{t}{where};")
        sets = []
        for e in entries.get(t, []):
            col = v.ident(e["column"])
            key = v.ident(e.get("params", {}).get("key_column") or e["column"])
            sets.append(f"  {col} = {v.expression(e, col, key, d)}")
        if sets:
            out.append(f"UPDATE {tgt}.{t} SET\n" + ",\n".join(sets) + ";")
            vacuum.append(f"VACUUM FULL {tgt}.{t};")
    out.append("COMMIT;")
    if vacuum:
        out.append("\n-- UPDATE keeps the pre-image row versions until vacuumed; VACUUM FULL rewrites")
        out.append("-- the table so the real values are gone from disk. Runs outside a transaction.")
        out.extend(vacuum)
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = v.common_args("Emit Postgres SQL for a physically masked copy.")
    ap.add_argument("--source-schema", required=True)
    ap.add_argument("--target-schema", required=True)
    a = ap.parse_args(argv)
    plan = v.load_plan(a.plan)
    sql = generate(plan, a.source_schema, a.target_schema, v.tables_of(plan, a.tables),
                   v.tenants_of(a.tenant_filter))
    return v.emit(sql, a.out)


if __name__ == "__main__":
    sys.exit(v.run(main))
