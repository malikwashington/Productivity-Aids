#!/usr/bin/env python3
"""catalog_comments.py - measure catalog comment coverage, then generate the COMMENT DDL that fixes it.

Answers "how much of this catalog is actually documented, and what exact DDL puts the business
dictionary into the database?": coverage per schema and table from a catalog-harvest columns.csv,
and COMMENT statements (postgres / redshift / snowflake / databricks) or dbt schema.yml
descriptions from a business dictionary CSV, with every quote escaped for the target dialect.

Usage:
    python catalog_comments.py coverage --columns columns.csv [--tables tables.csv]
                               [--dictionary dict.csv] [--min-coverage 80] [--gate current|projected]
                               [--format text|md|json] [--list-missing]
    python catalog_comments.py generate --dictionary dict.csv --dialect postgres|redshift|snowflake|databricks|dbt
                               [--columns columns.csv] [--tables tables.csv] [--include-kb-id]
                               [--databricks-style alter|comment-on] [--dbt-kind models|sources]
                               [--strict] [--out file]

Inputs:
    --columns      catalog-harvest columns.csv (table_schema, table_name, column_name, ...). The comment
                   is read from the first present of: comment, column_comment, description, remarks,
                   business_definition. The harvest scripts do not export comments; the vendor
                   extract.sql files in this module do.
    --tables       optional tables.csv (table_schema, table_name[, comment|table_comment|remarks])
    --dictionary   business dictionary CSV: object (schema.table or catalog.schema.table), column
                   (blank = table comment), description, optional kb_id
    --min-coverage percent of columns that must be documented (default 0 = report only)
    --gate         current (catalog as it is, default) | projected (catalog + dictionary)

Outputs:
    coverage   a per-table report (text, md or json) and a TOTAL line
    generate   DDL or schema.yml to stdout or --out. With --columns, entries whose comment already
               matches are skipped as unchanged, and entries naming unknown objects are warned on.

Exit codes: 0 ok, 1 coverage below --min-coverage or (with --strict) unknown dictionary targets,
2 bad input (missing file, missing column, conflicting dictionary definitions).
Standard library only. Nothing is executed against a database: run the generated file with your
approved client (psql -f, snowsql -f, a notebook) after review.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import OrderedDict
from pathlib import Path

COMMENT_COLS = ("comment", "column_comment", "description", "remarks", "business_definition")
TABLE_COMMENT_COLS = ("comment", "table_comment", "description", "remarks")
PLACEHOLDERS = {"", "tbd", "todo", "n/a", "na", "-", "none", "null", "?", "description"}
DIALECTS = ("postgres", "redshift", "snowflake", "databricks", "dbt")
LOWER_SIMPLE = re.compile(r"^[a-z_][a-z0-9_$]*$")
ANY_SIMPLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


class InputError(Exception):
    pass


# --------------------------------------------------------------------------- reading

def read_csv(path: str) -> tuple[list[str], list[dict]]:
    p = Path(path)
    if not p.is_file():
        raise InputError(f"file not found: {path}")
    with p.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        rows = [{(k or "").strip().lower(): (v or "") for k, v in row.items()} for row in r]
        return [h.strip().lower() for h in (r.fieldnames or [])], rows


def pick(headers: list[str], options) -> str | None:
    return next((h for h in options if h in headers), None)


def documented(text: str) -> bool:
    return text.strip().lower().rstrip(".") not in PLACEHOLDERS


def load_catalog(columns_path: str, tables_path: str | None):
    """Return (tables, has_table_comments). tables: OrderedDict[(schema, table)] -> info."""
    headers, rows = read_csv(columns_path)
    for need in ("table_schema", "table_name", "column_name"):
        if need not in headers:
            raise InputError(f"{columns_path}: missing column '{need}'")
    ccol = pick(headers, COMMENT_COLS)
    tables: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in rows:
        key = (r["table_schema"].strip(), r["table_name"].strip())
        t = tables.setdefault(key, {"columns": OrderedDict(), "comment": None})
        t["columns"][r["column_name"].strip()] = (r.get(ccol, "") if ccol else "").strip()
    has_tc = False
    if tables_path:
        th, trows = read_csv(tables_path)
        for need in ("table_schema", "table_name"):
            if need not in th:
                raise InputError(f"{tables_path}: missing column '{need}'")
        tcol = pick(th, TABLE_COMMENT_COLS)
        has_tc = tcol is not None
        for r in trows:
            key = (r["table_schema"].strip(), r["table_name"].strip())
            t = tables.setdefault(key, {"columns": OrderedDict(), "comment": None})
            if tcol:
                t["comment"] = r.get(tcol, "").strip()
    return tables, has_tc, ccol


def split_object(obj: str) -> tuple[str, str]:
    """'cat.schema.table' or 'schema.table' -> (schema-ish prefix, table)."""
    parts = [p for p in obj.strip().split(".")]
    if len(parts) < 2 or len(parts) > 3 or not all(parts):
        raise InputError(f"dictionary object must be schema.table or catalog.schema.table: {obj!r}")
    return ".".join(parts[:-1]), parts[-1]


def load_dictionary(path: str) -> list[dict]:
    headers, rows = read_csv(path)
    for need in ("object", "description"):
        if need not in headers:
            raise InputError(f"{path}: missing column '{need}'")
    seen: dict = {}
    out = []
    for i, r in enumerate(rows, start=2):
        obj, col = r["object"].strip(), r.get("column", "").strip()
        desc = r["description"].strip()
        if not obj or not documented(desc):
            print(f"warning: {path}:{i} skipped (empty object or placeholder description)", file=sys.stderr)
            continue
        split_object(obj)
        key = (obj.lower(), col.lower())
        if key in seen:
            if seen[key] != desc:
                raise InputError(f"{path}:{i} conflicting descriptions for {obj}.{col or '<table>'}")
            continue
        seen[key] = desc
        out.append({"object": obj, "column": col, "description": desc, "kb_id": r.get("kb_id", "").strip()})
    return out


def match_table(tables, obj: str):
    prefix, table = split_object(obj)
    schema = prefix.split(".")[-1]
    for (s, t), info in tables.items():
        if s.lower() == schema.lower() and t.lower() == table.lower():
            return info
    return None


# --------------------------------------------------------------------------- coverage

def pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 100.0


def coverage(tables, has_tc: bool, dictionary: list[dict] | None):
    dict_cols, dict_tabs = set(), set()
    for e in dictionary or []:
        prefix, table = split_object(e["object"])
        key = (prefix.split(".")[-1].lower(), table.lower())
        (dict_cols.add(key + (e["column"].lower(),)) if e["column"] else dict_tabs.add(key))
    rows, missing = [], []
    for (s, t), info in tables.items():
        cols = info["columns"]
        doc = [c for c, v in cols.items() if documented(v)]
        proj = [c for c in cols if c in doc or (s.lower(), t.lower(), c.lower()) in dict_cols]
        missing += [f"{s}.{t}.{c}" for c in cols if c not in doc]
        tc = info["comment"]
        rows.append({"schema": s, "table": t, "columns": len(cols), "documented": len(doc),
                     "pct": pct(len(doc), len(cols)), "projected": len(proj),
                     "table_comment": (None if tc is None else documented(tc)),
                     "table_comment_projected": bool((tc and documented(tc)) or (s.lower(), t.lower()) in dict_tabs)})
    ncol = sum(r["columns"] for r in rows)
    ndoc = sum(r["documented"] for r in rows)
    nproj = sum(r["projected"] for r in rows)
    ntc = sum(1 for r in rows if r["table_comment"])
    schemas: "OrderedDict[str, dict]" = OrderedDict()
    for r in rows:
        a = schemas.setdefault(r["schema"], {"tables": 0, "columns": 0, "documented": 0})
        a["tables"] += 1; a["columns"] += r["columns"]; a["documented"] += r["documented"]
    for a in schemas.values():
        a["pct"] = pct(a["documented"], a["columns"])
    total = {"tables": len(rows), "columns": ncol, "documented": ndoc, "pct": pct(ndoc, ncol),
             "projected": nproj, "projected_pct": pct(nproj, ncol),
             "tables_fully_documented": sum(1 for r in rows if r["columns"] and r["documented"] == r["columns"]),
             "tables_with_comment": (ntc if has_tc else None),
             "tables_with_comment_pct": (pct(ntc, len(rows)) if has_tc else None)}
    return {"tables": rows, "schemas": schemas, "total": total, "missing": missing}


def render_coverage(rep: dict, fmt: str, list_missing: bool, show_proj: bool) -> str:
    if fmt == "json":
        return json.dumps(rep, indent=2)
    t = rep["total"]
    tc = lambda v: "-" if v is None else ("yes" if v else "no")
    lines = []
    if fmt == "md":
        lines += ["| schema | table | columns | documented | % | table comment |", "|---|---|---:|---:|---:|---|"]
        lines += [f"| {r['schema']} | {r['table']} | {r['columns']} | {r['documented']} | {r['pct']} | {tc(r['table_comment'])} |"
                  for r in rep["tables"]]
        lines.append("")
    else:
        lines.append(f"{'schema':<20} {'table':<30} {'cols':>5} {'doc':>5} {'pct':>6}  table_comment")
        lines += [f"{r['schema']:<20} {r['table']:<30} {r['columns']:>5} {r['documented']:>5} {r['pct']:>6}  {tc(r['table_comment'])}"
                  for r in rep["tables"]]
    for s, a in rep["schemas"].items():
        lines.append(f"SCHEMA {s}: {a['documented']}/{a['columns']} columns ({a['pct']}%) in {a['tables']} tables")
    tw = ("n/a (no table comments in input)" if t["tables_with_comment"] is None
          else f"{t['tables_with_comment']}/{t['tables']} ({t['tables_with_comment_pct']}%)")
    lines.append(f"TOTAL columns {t['documented']}/{t['columns']} ({t['pct']}%); tables commented {tw}; "
                 f"tables fully documented {t['tables_fully_documented']}/{t['tables']}")
    if show_proj:
        lines.append(f"PROJECTED with dictionary: columns {t['projected']}/{t['columns']} ({t['projected_pct']}%)")
    if list_missing:
        lines += ["", "undocumented columns:"] + [f"  {m}" for m in rep["missing"]]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- DDL

def lit(s: str, dialect: str) -> str:
    if dialect == "databricks":   # Spark SQL: backslash escapes; '' would concatenate two literals
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if dialect == "snowflake":    # backslash is an escape character in Snowflake literals
        return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"
    return "'" + s.replace("'", "''") + "'"   # postgres / redshift (standard_conforming_strings)


def ident(name: str, dialect: str) -> str:
    if dialect == "databricks":
        return name if ANY_SIMPLE.match(name) else "`" + name.replace("`", "``") + "`"
    simple = ANY_SIMPLE if dialect == "snowflake" else LOWER_SIMPLE
    return name if simple.match(name) else '"' + name.replace('"', '""') + '"'


def qualified(obj: str, dialect: str) -> str:
    return ".".join(ident(p, dialect) for p in obj.split("."))


def comment_text(e: dict, include_kb: bool) -> str:
    return f"{e['description']} [{e['kb_id']}]" if include_kb and e["kb_id"] else e["description"]


def ddl(e: dict, dialect: str, include_kb: bool, db_style: str) -> str:
    obj, col, text = qualified(e["object"], dialect), e["column"], lit(comment_text(e, include_kb), dialect)
    c = ident(col, dialect) if col else ""
    if dialect in ("postgres", "redshift"):
        return f"COMMENT ON COLUMN {obj}.{c} IS {text};" if col else f"COMMENT ON TABLE {obj} IS {text};"
    if dialect == "snowflake":
        return (f"ALTER TABLE {obj} ALTER COLUMN {c} COMMENT {text};" if col
                else f"ALTER TABLE {obj} SET COMMENT = {text};")
    if not col:
        return f"COMMENT ON TABLE {obj} IS {text};"
    if db_style == "comment-on":
        return f"COMMENT ON COLUMN {obj}.{c} IS {text};"
    return f"ALTER TABLE {obj} ALTER COLUMN {c} COMMENT {text};"


def yq(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'


def dbt_yaml(entries: list[dict], kind: str, include_kb: bool) -> str:
    groups: "OrderedDict[tuple, dict]" = OrderedDict()
    for e in entries:
        prefix, table = split_object(e["object"])
        g = groups.setdefault((prefix.split(".")[-1], table), {"description": None, "columns": []})
        if e["column"]:
            g["columns"].append(e)
        else:
            g["description"] = e
    out = ["version: 2", ""]

    def table_block(table: str, g: dict, ind: str) -> list[str]:
        b = [f"{ind}- name: {yq(table)}"]
        if g["description"]:
            b.append(f"{ind}  description: {yq(comment_text(g['description'], include_kb))}")
        if g["columns"]:
            b.append(f"{ind}  columns:")
            for c in g["columns"]:
                b += [f"{ind}    - name: {yq(c['column'])}", f"{ind}      description: {yq(comment_text(c, include_kb))}"]
                if c["kb_id"]:
                    b += [f"{ind}      meta:", f"{ind}        kb_id: {yq(c['kb_id'])}"]
        return b

    if kind == "models":
        out.append("models:")
        for (_, table), g in groups.items():
            out += table_block(table, g, "  ")
    else:
        out.append("sources:")
        schemas: "OrderedDict[str, list]" = OrderedDict()
        for (schema, table), g in groups.items():
            schemas.setdefault(schema, []).append((table, g))
        for schema, items in schemas.items():
            out += [f"  - name: {yq(schema)}", f"    schema: {yq(schema)}", "    tables:"]
            for table, g in items:
                out += table_block(table, g, "      ")
    return "\n".join(out) + "\n"


def generate(a) -> int:
    entries = load_dictionary(a.dictionary)
    unknown = 0
    if a.columns:
        tables, _, ccol = load_catalog(a.columns, a.tables)
        if ccol is None:
            raise InputError(f"no comment column found in {a.columns} (looked for: {', '.join(COMMENT_COLS)})")
        kept = []
        for e in entries:
            info = match_table(tables, e["object"])
            if info is None or (e["column"] and e["column"].lower() not in {c.lower() for c in info["columns"]}):
                unknown += 1
                print(f"warning: not in catalog: {e['object']}.{e['column'] or '<table>'}", file=sys.stderr)
                kept.append(e)
                continue
            current = (next((v for c, v in info["columns"].items() if c.lower() == e["column"].lower()), "")
                       if e["column"] else (info["comment"] or ""))
            if current.strip() == comment_text(e, a.include_kb_id):
                continue   # unchanged: already the comment in the catalog
            kept.append(e)
        entries = kept
    if a.dialect == "dbt":
        text = dbt_yaml(entries, a.dbt_kind, a.include_kb_id)
    else:
        stmts = [ddl(e, a.dialect, a.include_kb_id, a.databricks_style) for e in entries]
        head = [f"-- generated by catalog_comments.py for {a.dialect}; {len(stmts)} statements; review before running"]
        if a.dialect in ("postgres", "redshift") and stmts:
            stmts = ["BEGIN;"] + stmts + ["COMMIT;"]
        text = "\n".join(head + stmts) + "\n"
    if a.out:
        with open(Path(a.out), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
            fh.write(text)
        print(f"wrote {a.out} ({len(entries)} entries)", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 1 if (a.strict and unknown) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("coverage")
    c.add_argument("--columns", required=True)
    c.add_argument("--tables")
    c.add_argument("--dictionary")
    c.add_argument("--min-coverage", type=float, default=0.0)
    c.add_argument("--gate", choices=("current", "projected"), default="current")
    c.add_argument("--format", choices=("text", "md", "json"), default="text")
    c.add_argument("--list-missing", action="store_true")
    g = sub.add_parser("generate")
    g.add_argument("--dictionary", required=True)
    g.add_argument("--dialect", choices=DIALECTS, required=True)
    g.add_argument("--columns")
    g.add_argument("--tables")
    g.add_argument("--include-kb-id", action="store_true")
    g.add_argument("--databricks-style", choices=("alter", "comment-on"), default="alter")
    g.add_argument("--dbt-kind", choices=("models", "sources"), default="models")
    g.add_argument("--strict", action="store_true")
    g.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "generate":
            return generate(a)
        tables, has_tc, ccol = load_catalog(a.columns, a.tables)
        if ccol is None:
            raise InputError(f"no comment column found in {a.columns} (looked for: {', '.join(COMMENT_COLS)})")
        dictionary = load_dictionary(a.dictionary) if a.dictionary else None
        rep = coverage(tables, has_tc, dictionary)
        sys.stdout.write(render_coverage(rep, a.format, a.list_missing, dictionary is not None))
        got = rep["total"]["projected_pct" if a.gate == "projected" else "pct"]
        if got < a.min_coverage:
            print(f"FAIL coverage {got}% < --min-coverage {a.min_coverage}% ({a.gate})", file=sys.stderr)
            return 1
        return 0
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
