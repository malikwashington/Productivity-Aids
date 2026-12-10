"""Extract a source-to-target mapping (STTM) workbook into flat lineage CSVs.

Answers: "which physical tables / columns does each report's SQL use, which reports have unusable SQL,
and how do business fields map to source fields?"

Usage:
    python extract_sttm.py --workbook <workbook.xlsx> --out-dir <folder> [--config sttm.json] [--no-sql-files]

Each tab is classified by its header row:
    header contains "Report Name"  -> query tab: report name | backend SQL (one report per row)
    header contains "Source Field" -> row-layout mapping tab: Field Name (Business) | Source Field |
                                      Transformation Logic | Data Type | Table Name
    anything else                  -> wide-layout tab: one column per table, field names below

Config (optional, see sttm.example.json; tab names are matched case-insensitively):
    tab_to_package     {"<tab name>": "<package / model name>"}   joins mapping tabs to your BI model names;
                                                                     unmapped mapping tabs are reported as unmapped_tab
    query_tab_dialect  {"<tab name>": ["<sqlglot dialect>", ["<fallback>", null]]}
    default_dialect    ["redshift", ["postgres", null]]             used for query tabs not listed

SQL analysis (sqlglot): strip leading labels such as "Some Report :"; classify placeholder text as no_sql; flag
truncated SQL (Excel 32,767-char cell limit, or 30,000+ chars with unclosed parens / quotes); parse with the tab
dialect and fallbacks, splitting statements pasted back to back; trace every outer SELECT column through aliases,
derived tables (including positional column lists), CTEs and UNION branches to schema.table.column; unparseable
SQL gets a partial analysis (output labels + tables seen before the cut-off).

Outputs (--out-dir): sttm_field_mappings.csv, sttm_table_fields.csv, sttm_reports.csv (sql_status ok / truncated /
no_sql / missing / parse_error), sttm_report_columns.csv (report_label, expression, source_columns, aggregations,
unresolved), sttm_report_tables.csv, sttm_report_joins.csv, sttm_report_filters.csv, sttm_issues.csv,
report_sql/<tab prefix>/NNN_<report>.sql, sttm_extract_summary.json.
Report ids (report_seq) are row numbers on the query tab, so inserting rows renumbers reports.
The workbook is opened read-only.

Requires: openpyxl, sqlglot.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

try:
    import openpyxl
    import sqlglot
    from sqlglot import exp
except ImportError as e:  # pragma: no cover
    sys.exit(f"Missing dependency: {e}. Run: python -m pip install --user openpyxl sqlglot")

EXCEL_CELL_LIMIT = 32767
ORACLE_PSEUDO_COLUMNS = {"rownum", "rowid", "sysdate", "systimestamp", "level", "user"}

DEFAULT_DIALECT = ("redshift", ["postgres", None])


def load_config(path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
    tab_to_package = {k.strip().lower(): v for k, v in cfg.get("tab_to_package", {}).items()}
    dialects = {k.strip().lower(): (v[0], list(v[1])) for k, v in cfg.get("query_tab_dialect", {}).items()}
    d = cfg.get("default_dialect")
    return tab_to_package, dialects, ((d[0], list(d[1])) if d else DEFAULT_DIALECT)


def clean(v) -> str:
    return "" if v is None else str(v).strip()


def slug(s: str, n=60) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:n] or "report"


def long_path(p: Path) -> Path:
    """Windows paths over 260 chars need the \\\\?\\ prefix."""
    if os.name == "nt":
        s = str(p.resolve())
        return Path(s if s.startswith("\\\\?\\") else "\\\\?\\" + s)
    return p


def write_text_safely(path: Path, text: str, attempts: int = 4) -> bool:
    """Skip unchanged files and retry briefly: file sync clients can hold a lock on files they are uploading."""
    p = long_path(path)
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return True
    for i in range(attempts):
        try:
            p.write_text(text, encoding="utf-8")
            return True
        except PermissionError:
            time.sleep(1.5 * (i + 1))
    return False


def write_csv(path: Path, rows: list[dict], fields: list[str]):
    with long_path(path).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})


# ---------------------------------------------------------------- tab classification
def classify(header: list[str]) -> str:
    h = [x.lower() for x in header]
    if any("report name" in x for x in h):
        return "query"
    if any("source field" in x for x in h):
        return "row_mapping"
    return "wide"


def header_index(header: list[str], *needles: str) -> int | None:
    for i, x in enumerate(header):
        lx = x.lower()
        if all(n in lx for n in needles):
            return i
    return None


# ---------------------------------------------------------------- project tabs
def extract_row_mapping(ws, tab, package):
    rows = list(ws.iter_rows(values_only=True))
    header = [clean(c) for c in rows[0]]
    ib = header_index(header, "field name")
    isrc = header_index(header, "source field")
    itr = header_index(header, "transformation")
    idt = header_index(header, "data type")
    itb = header_index(header, "table")
    out = []
    for n, r in enumerate(rows[1:], start=2):
        g = lambda i: clean(r[i]) if i is not None and i < len(r) else ""
        biz, src, tr, dt, tb = g(ib), g(isrc), g(itr), g(idt), g(itb)
        if not (biz or src):
            continue
        out.append({
            "tab": tab, "package": package, "excel_row": n, "business_name": biz, "source_field": src,
            "transformation": tr, "is_direct_mapping": tr.lower() in ("direct mapping", "direct", ""),
            "data_type": dt, "table_name": tb,
        })
    return out


def extract_wide(ws, tab, package):
    rows = list(ws.iter_rows(values_only=True))
    header = [clean(c) for c in rows[0]]
    out = []
    for ci, tbl in enumerate(header):
        if not tbl:
            continue
        for n, r in enumerate(rows[1:], start=2):
            v = clean(r[ci]) if ci < len(r) else ""
            if v:
                out.append({"tab": tab, "package": package, "table_name": tbl, "field_name": v,
                            "ordinal": n - 1})
    return out


# ---------------------------------------------------------------- SQL analysis
LABEL_PREFIX_RE = re.compile(r"^\s*([A-Za-z][\w \-]{0,60}?)\s*:\s*(?=(select|with)\b)", re.I)


def balance(sql: str) -> tuple[int, bool]:
    """(open-paren excess, inside-a-quote-at-end) ignoring parens inside quotes."""
    depth, quote = 0, None
    for ch in sql:
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
    return depth, quote is not None


def split_statements(sql: str) -> list[str]:
    """Split SQL pasted back-to-back without ';' at top-level lines that start with SELECT / WITH."""
    parts, start, depth, quote, i = [], 0, 0, None, 0
    while i < len(sql):
        ch = sql[i]
        if quote:
            quote = None if ch == quote else quote
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "\n" and depth == 0 and re.match(r"\s*(select|with)\b", sql[i + 1:i + 12], re.I):
            if sql[start:i].strip():
                parts.append(sql[start:i])
                start = i + 1
        i += 1
    parts.append(sql[start:])
    return [p for p in parts if p.strip()]


def prepare_sql(raw: str) -> tuple[str, str, list[str]]:
    """Returns (status, sql_to_parse, notes). Status: missing | no_sql | truncated | ok."""
    notes = []
    if not raw:
        return "missing", "", ["empty cell"]
    if not re.search(r"\b(select|with)\b", raw, re.I):
        return "no_sql", "", [raw[:120]]
    sql = raw
    m = LABEL_PREFIX_RE.match(sql)
    if m:
        sql = sql[m.end():]
        notes.append(f"removed leading label '{m.group(1)}:'")
    depth, open_quote = balance(sql)
    if len(raw) >= EXCEL_CELL_LIMIT - 10 or (len(raw) >= 30000 and (depth > 0 or open_quote)):
        notes.append(f"length {len(raw)} at the Excel 32,767-char cell limit"
                     + (f"; {depth} unclosed '('" if depth > 0 else "") + ("; unclosed quote" if open_quote else ""))
        return "truncated", sql, notes
    return "ok", sql, notes


def parse_sql(sql: str, dialect: str, fallbacks: list):
    """Returns (tree, dialect_used, n_statements, error, note)."""
    errors = []
    for d in [dialect] + fallbacks:
        try:
            stmts = [s for s in sqlglot.parse(sql, read=d) if s is not None]
            if stmts:
                return stmts[0], (d or "generic"), len(stmts), "", ""
        except Exception as e:  # sqlglot raises ParseError / TokenError
            errors.append(f"{d or 'generic'}: {str(e).splitlines()[0][:200]}")
    parts = split_statements(sql)
    if len(parts) > 1:
        try:
            trees = [sqlglot.parse_one(p, read=dialect) for p in parts]
            return trees[0], dialect, len(trees), "", f"{len(parts)} statements pasted without ';' (first analysed)"
        except Exception as e:
            errors.append(f"split into {len(parts)} statements: {str(e).splitlines()[0][:200]}")
    return None, "", 0, " | ".join(errors), ""


def branches(node) -> list:
    """Select branches of a (possibly UNIONed) query, in order."""
    if isinstance(node, exp.Subquery):
        node = node.this
    if isinstance(node, exp.Union):
        return branches(node.left) + branches(node.right)
    if isinstance(node, exp.Select):
        return [node]
    return []


class Analyzer:
    def __init__(self, tree):
        self.tree = tree
        self.ctes = {}
        for cte in tree.find_all(exp.CTE):
            self.ctes[cte.alias_or_name.lower()] = cte.this

    def sources(self, sel: exp.Select) -> dict:
        """alias -> ('table', 'schema.table') | ('derived', query, [column-list]) for one SELECT scope."""
        out = {}
        items = []
        frm = get_from(sel)
        if frm is not None:
            items.append(frm.this)
        for j in sel.args.get("joins") or []:
            items.append(j.this)
        for it in items:
            if isinstance(it, exp.Table):
                key = (it.alias_or_name or it.name).lower()
                if it.name.lower() in self.ctes and not it.db:
                    out[key] = ("derived", self.ctes[it.name.lower()], [])
                else:
                    out[key] = ("table", ".".join(p for p in (it.db, it.name) if p), [])
            elif isinstance(it, exp.Subquery):
                # Some BI tools write derived tables as ( ... ) "alias"("c1", "c2", ...): columns are positional
                alias = it.args.get("alias")
                col_list = [c.name.lower() for c in alias.columns] if alias is not None else []
                out[(it.alias_or_name or "").lower()] = ("derived", it.this, col_list)
        return out

    def resolve(self, col: exp.Column, sel: exp.Select, aggs: set, depth=0) -> list[str]:
        if depth > 25:
            return []
        srcs = self.sources(sel)
        q = (col.table or "").lower()
        if not q and col.name.lower() in ORACLE_PSEUDO_COLUMNS:
            return [f"(pseudo-column) {col.name.upper()}"]
        if q:
            src = srcs.get(q)
        else:
            src = next(iter(srcs.values())) if len(srcs) == 1 else None
        if src is None:
            return [f"?{col.table + '.' if col.table else ''}{col.name}"]
        kind, val, col_list = src
        if kind == "table":
            return [f"{val}.{col.name}"]
        out = []
        pos = col_list.index(col.name.lower()) if col.name.lower() in col_list else None
        for b in branches(val):
            if pos is not None:
                proj = b.expressions[pos] if pos < len(b.expressions) else None
            else:
                proj = next((p for p in b.expressions if p.alias_or_name.lower() == col.name.lower()), None)
            if proj is None:
                if any(isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))
                       for p in b.expressions):
                    out += self.resolve(exp.column(col.name), b, aggs, depth + 1)
                continue
            aggs.update(f.key.upper() for f in proj.find_all(exp.AggFunc))
            for c in proj.find_all(exp.Column):
                out += self.resolve(c, b, aggs, depth + 1)
        return list(dict.fromkeys(out))


def get_from(sel):
    """sqlglot >= 26 stores FROM under 'from_'; older versions under 'from'."""
    return sel.args.get("from_") or sel.args.get("from")


def select_depth(sel) -> int:
    """Number of enclosing SELECTs (0 = outermost query)."""
    d, p = 0, sel.parent
    while p is not None:
        if isinstance(p, exp.Select):
            d += 1
        p = p.parent
    return d


def split_and(cond) -> list:
    if isinstance(cond, exp.And):
        return split_and(cond.left) + split_and(cond.right)
    if isinstance(cond, exp.Paren) and isinstance(cond.this, exp.And):
        return split_and(cond.this)
    return [cond]


TABLE_REF_RE = re.compile(r'\b(?:from|join)\s+((?:"?\w+"?\s*\.\s*){1,2}"?\w+"?)', re.I)


def partial_analysis(tab, report, sql, dialect):
    """For SQL that cannot be parsed (usually truncated): the outer SELECT list up to its first
    top-level FROM still gives the report labels; regex finds physical tables seen before the cut."""
    cols, tables = [], []
    depth, quote, cut = 0, None, None
    for m in re.finditer(r"""[()'"]|\bfrom\b""", sql, re.I):
        tok = m.group(0)
        if quote:
            quote = None if tok == quote else quote
        elif tok in ("'", '"'):
            quote = tok
        elif tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif depth == 0:
            cut = m.start()
            break
    if cut:
        try:
            sel = sqlglot.parse_one(sql[:cut], read=dialect)
            for i, proj in enumerate(sel.expressions if isinstance(sel, exp.Select) else [], start=1):
                body = proj.this if isinstance(proj, exp.Alias) else proj
                cols.append({"tab": tab, "report_name": report, "ordinal": i, "report_label": proj.alias_or_name,
                             "expression": body.sql(dialect=dialect)[:2000],
                             "is_passthrough": isinstance(body, exp.Column), "source_columns": "",
                             "source_tables": "", "aggregations": "; ".join(sorted(
                                 {f.key.upper() for f in proj.find_all(exp.AggFunc)})),
                             "unresolved": "partial"})
        except Exception:
            pass
    seen = set()
    for t in TABLE_REF_RE.findall(sql):
        full = ".".join(p.strip().strip('"') for p in t.split("."))
        full = ".".join(full.split(".")[-2:])
        if full.lower() not in seen:
            seen.add(full.lower())
            tables.append({"tab": tab, "report_name": report, "table": full, "alias": ""})
    return cols, tables


def analyse_report(tab, report, raw, dialect, fallbacks):
    status, sql, notes = prepare_sql(raw)
    rec = {"tab": tab, "report_name": report, "sql_status": status, "status_note": "; ".join(notes),
           "sql_length": len(raw), "dialect_used": "", "statements": 0, "parse_error": "",
           "has_union": False, "has_subquery": False, "has_cte": False, "n_tables": 0,
           "tables": "", "n_output_columns": 0, "n_joins": 0, "n_filters": 0,
           "has_aggregation": False, "group_by": ""}
    cols, tables, joins, filters = [], [], [], []
    if status in ("missing", "no_sql"):
        return rec, cols, tables, joins, filters
    tree, d_used, n_stmts, err, pnote = parse_sql(sql, dialect, fallbacks)
    rec["dialect_used"], rec["statements"] = d_used, n_stmts
    if pnote:
        notes.append(pnote)
    if tree is not None and d_used != (dialect or "generic"):
        notes.append(f"parsed with fallback dialect {d_used}")
    rec["status_note"] = "; ".join(notes)
    if tree is None:
        rec["parse_error"] = err
        if status == "ok":
            rec["sql_status"] = "parse_error"
        cols, tables = partial_analysis(tab, report, sql, dialect)
        if cols or tables:
            rec["status_note"] += "; partial: output labels and tables seen before the error / cut-off"
            rec["n_output_columns"], rec["n_tables"] = len(cols), len({t["table"].lower() for t in tables})
            rec["tables"] = "; ".join(sorted({t["table"] for t in tables}))
        return rec, cols, tables, joins, filters
    an = Analyzer(tree)
    rec["has_union"] = bool(list(tree.find_all(exp.Union)))
    rec["has_subquery"] = bool(list(tree.find_all(exp.Subquery)))
    rec["has_cte"] = bool(an.ctes)

    # tables (physical only; CTE references excluded)
    seen = set()
    for t in tree.find_all(exp.Table):
        if t.name.lower() in an.ctes and not t.db:
            continue
        full = ".".join(p for p in (t.db, t.name) if p)
        key = (full.lower(), (t.alias_or_name or "").lower())
        if key in seen:
            continue
        seen.add(key)
        tables.append({"tab": tab, "report_name": report, "table": full, "alias": t.alias_or_name})
    rec["n_tables"] = len({t["table"].lower() for t in tables})
    rec["tables"] = "; ".join(sorted({t["table"] for t in tables}))

    # output columns = first branch of the outermost query (labels shown in the report)
    top = branches(tree.this if isinstance(tree, exp.Subquery) else tree)
    outer = top[0] if top else None
    if outer is not None:
        for i, proj in enumerate(outer.expressions, start=1):
            aggs = {f.key.upper() for f in proj.find_all(exp.AggFunc)}
            srcs = []
            for c in proj.find_all(exp.Column):
                srcs += an.resolve(c, outer, aggs)
            body = proj.this if isinstance(proj, exp.Alias) else proj
            cols.append({
                "tab": tab, "report_name": report, "ordinal": i, "report_label": proj.alias_or_name,
                "expression": body.sql(dialect=dialect)[:2000],
                "is_passthrough": isinstance(body, exp.Column),
                "source_columns": "; ".join(dict.fromkeys(srcs)),
                "source_tables": "; ".join(dict.fromkeys(s.rsplit(".", 1)[0] for s in srcs if not s.startswith("?"))),
                "aggregations": "; ".join(sorted(aggs)), "unresolved": any(s.startswith("?") for s in srcs),
            })
        gb = outer.args.get("group")
        rec["group_by"] = "; ".join(e.sql(dialect=dialect) for e in gb.expressions)[:2000] if gb else ""
    rec["n_output_columns"] = len(cols)
    rec["has_aggregation"] = any(c["aggregations"] for c in cols) or bool(list(tree.find_all(exp.AggFunc)))

    # joins and filters across every SELECT scope (depth 0 = outermost)
    for sel in tree.find_all(exp.Select):
        depth = select_depth(sel)
        scope = "outer" if depth == 0 else f"subquery_{depth}"
        frm = get_from(sel)
        left = frm.this.sql(dialect=dialect)[:200] if frm is not None and not isinstance(frm.this, exp.Subquery) \
            else (frm.this.alias_or_name if frm is not None else "")
        for j in sel.args.get("joins") or []:
            tgt = j.this
            joins.append({
                "tab": tab, "report_name": report, "scope": scope,
                "join_type": " ".join(x for x in (j.args.get("method") or "", j.side or "", j.kind or "") if x).upper() or "INNER",
                "left_source": left,
                "right_source": tgt.sql(dialect=dialect)[:200] if isinstance(tgt, exp.Table) else f"(derived) {tgt.alias_or_name}",
                "on_condition": j.args["on"].sql(dialect=dialect)[:2000] if j.args.get("on") else
                                ("USING " + ", ".join(u.sql() for u in j.args.get("using"))) if j.args.get("using") else "",
            })
        for clause in ("where", "having"):
            c = sel.args.get(clause)
            if c is None:
                continue
            for pred in split_and(c.this):
                filters.append({"tab": tab, "report_name": report, "scope": scope, "clause": clause.upper(),
                                "predicate": pred.sql(dialect=dialect)[:2000],
                                "columns": "; ".join(dict.fromkeys(x.sql() for x in pred.find_all(exp.Column)))})
    rec["n_joins"], rec["n_filters"] = len(joins), len(filters)
    return rec, cols, tables, joins, filters


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workbook", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--no-sql-files", action="store_true", help="do not write one .sql file per report")
    ap.add_argument("--config", type=Path, help="JSON with tab_to_package / query_tab_dialect / default_dialect")
    a = ap.parse_args(argv)
    tab_to_package, query_tab_dialect, default_dialect = load_config(a.config)
    out = a.out_dir
    out.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.load_workbook(a.workbook, read_only=True, data_only=True)
    mappings, wide, reports, rcols, rtabs, rjoins, rfilters, issues = [], [], [], [], [], [], [], []
    tab_summary = {}
    for ws in wb.worksheets:
        first = next(ws.iter_rows(values_only=True, max_row=1), ())
        header = [clean(c) for c in first]
        kind = classify(header)
        tab_l = ws.title.strip().lower()
        package = tab_to_package.get(tab_l, "")
        if kind == "row_mapping":
            rows = extract_row_mapping(ws, ws.title, package)
            mappings += rows
            tab_summary[ws.title] = {"kind": "project (row layout)", "package": package, "rows": len(rows)}
        elif kind == "wide":
            rows = extract_wide(ws, ws.title, package)
            wide += rows
            tab_summary[ws.title] = {"kind": "project (wide layout)" if package else "inventory (wide layout)",
                                     "package": package, "tables": len({r["table_name"] for r in rows}),
                                     "fields": len(rows)}
        else:
            dialect, fallbacks = query_tab_dialect.get(tab_l, default_dialect)
            irep = header_index(header, "report name")
            isql = next((i for i, h in enumerate(header) if i != irep and h), 1)
            sql_dir = out / "report_sql" / slug(ws.title.split()[0].lower(), 10)
            if not a.no_sql_files:
                long_path(sql_dir).mkdir(parents=True, exist_ok=True)
            n = 0
            for r in ws.iter_rows(min_row=2, values_only=True):
                name = clean(r[irep]) if irep < len(r) else ""
                if not name:
                    continue
                n += 1
                raw = clean(r[isql]) if isql < len(r) else ""
                rec, cols, tabs, joins, filters = analyse_report(ws.title, name, raw, dialect, fallbacks)
                rec["report_seq"] = n
                reports.append(rec)
                rcols += cols; rtabs += tabs; rjoins += joins; rfilters += filters
                if rec["sql_status"] != "ok" or any(c["unresolved"] for c in cols):
                    issues.append({"tab": ws.title, "report_seq": n, "report_name": name,
                                   "issue": rec["sql_status"] if rec["sql_status"] != "ok" else "unresolved_columns",
                                   "detail": rec["parse_error"] or rec["status_note"] or
                                             "; ".join(c["report_label"] for c in cols if c["unresolved"])[:500]})
                if raw and not a.no_sql_files and rec["sql_status"] != "no_sql":
                    if not write_text_safely(sql_dir / f"{n:03d}_{slug(name, 40)}.sql", raw):
                        print(f"[WARN] could not write SQL file for {ws.title} #{n} (file locked)", file=sys.stderr)
            st = Counter(x["sql_status"] for x in reports if x["tab"] == ws.title)
            tab_summary[ws.title] = {"kind": "query", "dialect": dialect, "reports": n, "sql_status": dict(st)}
        print(f"[OK] {ws.title}: {tab_summary[ws.title]}")

    for t, s in tab_summary.items():
        if s["kind"].startswith("project") and not s["package"]:
            issues.append({"tab": t, "report_seq": "", "report_name": "", "issue": "unmapped_tab",
                           "detail": "add to tab_to_package in --config"})

    write_csv(out / "sttm_field_mappings.csv", mappings,
              ["tab", "package", "excel_row", "business_name", "source_field", "transformation",
               "is_direct_mapping", "data_type", "table_name"])
    write_csv(out / "sttm_table_fields.csv", wide, ["tab", "package", "table_name", "field_name", "ordinal"])
    write_csv(out / "sttm_reports.csv", reports,
              ["tab", "report_seq", "report_name", "sql_status", "status_note", "sql_length", "dialect_used",
               "statements", "parse_error", "has_union", "has_subquery", "has_cte", "n_tables", "tables",
               "n_output_columns", "n_joins", "n_filters", "has_aggregation", "group_by"])
    write_csv(out / "sttm_report_columns.csv", rcols,
              ["tab", "report_name", "ordinal", "report_label", "expression", "is_passthrough",
               "source_columns", "source_tables", "aggregations", "unresolved"])
    write_csv(out / "sttm_report_tables.csv", rtabs, ["tab", "report_name", "table", "alias"])
    write_csv(out / "sttm_report_joins.csv", rjoins,
              ["tab", "report_name", "scope", "join_type", "left_source", "right_source", "on_condition"])
    write_csv(out / "sttm_report_filters.csv", rfilters,
              ["tab", "report_name", "scope", "clause", "predicate", "columns"])
    write_csv(out / "sttm_issues.csv", issues, ["tab", "report_seq", "report_name", "issue", "detail"])
    summary = {"workbook": str(a.workbook), "tabs": tab_summary,
               "totals": {"field_mappings": len(mappings), "wide_fields": len(wide), "reports": len(reports),
                          "report_columns": len(rcols), "joins": len(rjoins), "filters": len(rfilters),
                          "issues": dict(Counter(i["issue"] for i in issues))}}
    long_path(out / "sttm_extract_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["totals"], indent=2))


if __name__ == "__main__":
    main()
