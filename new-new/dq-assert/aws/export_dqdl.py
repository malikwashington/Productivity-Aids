#!/usr/bin/env python3
"""export_dqdl.py - export a dq-assert suite as Glue Data Quality DQDL rulesets, one per table.

Answers "can the same agreed checks run as a Glue Data Quality ruleset?". Mapping:
    not_null        -> IsComplete "col"              unique (1 col)  -> IsUnique "col"
    unique (n cols) -> CustomSql (duplicate groups = 0)
    accepted_values -> ColumnValues "col" in [...]   range -> ColumnValues "col" between / >= / <=
    regex           -> ColumnValues "col" matches "pattern"
    row_count       -> RowCount between / >= / <=    freshness -> DataFreshness "col" <= N hours
    referential     -> ReferentialIntegrity "col" "<alias>.<ref_col>" = 1.0 (needs the reference
                       dataset registered under that alias in the Glue job)
    custom_sql      -> CustomSql "SELECT COUNT(*) FROM (<sql>)" = 0
`where` filters have no DQDL equivalent: those checks are emitted as CustomSql. DQDL has no
severity field, so warn checks are written to a separate <table>.warn.dqdl ruleset.

Usage:
    python export_dqdl.py --suite ../suite.json --out dqdl/

Load a ruleset with the approved CLI, e.g.
    aws glue create-data-quality-ruleset --name <name> --ruleset file://dqdl/<table>.dqdl \
        --target-table TableName=<table>,DatabaseName=<db>
Exit codes: 0 written, 2 bad input. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def s(v) -> str:
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def lit(v) -> str:
    return repr(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else s(v)


def bounds(chk) -> str:
    lo, hi = chk.get("min"), chk.get("max")
    if lo is not None and hi is not None:
        return f"between {lit(lo)} and {lit(hi)}"
    return f">= {lit(lo)}" if lo is not None else f"<= {lit(hi)}"


def custom(sql: str) -> str:
    return f"CustomSql {s('SELECT COUNT(*) FROM (' + sql + ') f')} = 0"


def rule(chk) -> str:
    t, tbl = chk["type"], "primary"
    cols = chk.get("columns") or [chk.get("column")]
    c = cols[0]
    if t == "custom_sql":
        return custom(chk["sql"].strip().rstrip(";"))
    if chk.get("where"):
        w = chk["where"]
        preds = {
            "not_null": " OR ".join(f"{x} IS NULL" for x in cols),
            "accepted_values": f"{c} NOT IN ({', '.join(lit(v).replace(chr(34), chr(39)) for v in chk.get('values', []))})",
            "range": " OR ".join(p for p in ([f"{c} < {chk['min']}"] if chk.get("min") is not None else [])
                                 + ([f"{c} > {chk['max']}"] if chk.get("max") is not None else [])),
        }
        if t in preds:
            return custom(f"SELECT * FROM {tbl} WHERE ({w}) AND ({preds[t]})")
        if t == "unique":
            k = ", ".join(cols)
            return custom(f"SELECT {k} FROM {tbl} WHERE ({w}) GROUP BY {k} HAVING COUNT(*) > 1")
        raise ValueError(f"check {chk['name']}: 'where' on {t} has no DQDL form; express it as custom_sql")
    if t == "not_null":
        return " and ".join(f"IsComplete {s(x)}" for x in cols)
    if t == "unique":
        if len(cols) == 1:
            return f"IsUnique {s(c)}"
        k = ", ".join(cols)
        return custom(f"SELECT {k} FROM {tbl} GROUP BY {k} HAVING COUNT(*) > 1")
    if t == "accepted_values":
        return f"ColumnValues {s(c)} in [{', '.join(s(v) for v in chk['values'])}]"
    if t == "range":
        return f"ColumnValues {s(c)} {bounds(chk)}"
    if t == "regex":
        return f"ColumnValues {s(c)} matches {s(chk['pattern'])}"
    if t == "row_count":
        return f"RowCount {bounds(chk)}"
    if t == "freshness":
        return f"DataFreshness {s(c)} <= {chk['max_age_hours']} hours"
    if t == "referential":
        alias = chk["ref_table"].split(".")[-1]
        return f"ReferentialIntegrity {s(c)} {s(alias + '.' + chk['ref_column'])} = 1.0"
    raise ValueError(f"unknown type {t}")


def export(suite: dict) -> dict:
    sets = {}
    for chk in suite["checks"]:
        table = chk.get("table", "custom").split(".")[-1]
        key = f"{table}.warn" if chk.get("severity") == "warn" else table
        sets.setdefault(key, []).append((chk.get("name", ""), rule(chk)))
    return sets


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        sets = export(json.loads(a.suite.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError) as e:
        print(f"[ERROR] could not export {a.suite}: {e}", file=sys.stderr)
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    for name, rules in sorted(sets.items()):
        body = ",\n".join(f"    {r}" for _, r in rules)
        (a.out / f"{name}.dqdl").write_text(f"Rules = [\n{body}\n]\n", encoding="utf-8")
        print(f"wrote {a.out / (name + '.dqdl')}: {len(rules)} rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())
