"""Extract a source-to-target mapping (STTM) workbook into flat lineage CSVs.

Answers: "which physical tables / columns does each report's SQL use, which reports have unusable SQL,
and how do business fields map to source fields?"

Usage:
    python extract_sttm.py --workbook <workbook.xlsx> --out-dir <folder> [--config sttm.json] [--no-sql-files]

Each tab is classified by its header row:
    header contains "Report Name"  -> query tab: report name | backend SQL (one report per row)
    header contains "Source Field" -> row-layout mapping tab: Field Name (Business) | Source Field |
                                      Transformation Logic | Data Type | Table Name
    anything else                  -> wide-layout tab (one column per table, field names below) if over half its cells
                                      are column names or the tab is in tab_to_package; otherwise skipped and listed in
                                      sttm_issues.csv as unrecognised_tab

Config (optional, see sttm.example.json; tab names are matched case-insensitively):
    tab_to_package     {"<tab name>": "<package / model name>"}   joins mapping tabs to your BI model names;
                                                                     unmapped mapping tabs are reported as unmapped_tab
    query_tab_dialect  {"<tab name>": ["<sqlglot dialect>", ["<fallback>", null]]}
    default_dialect    ["redshift", ["postgres", null]]             used for query tabs not listed

SQL analysis (sqlglot): strip leading labels such as "Some Report :"; classify placeholder text as no_sql; flag
truncated SQL (Excel 32,767-char cell limit, or 30,000+ chars with unclosed parens / quotes); parse with the tab
dialect and fallbacks, splitting statements pasted back to back; trace every outer SELECT column through aliases,
derived tables (including positional column lists), CTEs and UNION branches to schema.table.column; unparseable
SQL gets a partial analysis (output labels + schema-qualified tables seen before the cut-off).

Outputs (--out-dir): sttm_field_mappings.csv, sttm_table_fields.csv, sttm_reports.csv (sql_status ok / truncated /
no_sql / missing / parse_error), sttm_report_columns.csv (report_label, expression, source_columns, aggregations,
unresolved), sttm_report_tables.csv, sttm_report_joins.csv, sttm_report_filters.csv, sttm_issues.csv,
report_sql/<tab name>_<hash>/NNN_<report>.sql, sttm_extract_summary.json. is_direct_mapping is empty when the
transformation cell is blank.
Report ids (report_seq) count the named reports on the query tab, so inserting rows renumbers reports. The four
per-report CSVs carry tab and report_seq (right after tab) so two same-named reports on a tab stay apart.
Source refs the extractor is not sure of start with '?'; columns are traced in the SELECT scope they sit in, and
CTE names only where they are visible. sttm_report_tables.csv lists tables the statement reads: not CTEs, not the
table it writes to, not temp tables or tables created by an earlier statement in the cell.
sttm_reports.csv ends with not_analysed: empty when the whole statement was analysed, else the reasons (extra
statements, set operation, no tables, SELECT *, ...), each also listed in sttm_issues.csv as not_fully_analysed.
A tab that raises an error is left out of every CSV and listed in sttm_issues.csv as tab_error; the rest is still
written and the exit code is 1. .sql files written before the error stay in report_sql/.
The workbook is opened read-only.

Requires: openpyxl, sqlglot.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, deque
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
    return "other"


FIELD_NAME_RE = re.compile(r"[A-Za-z_#$][\w#$]*")


def looks_like_table_list(wide_rows: list[dict]) -> bool:
    """More than half the cells under the headers are column names; a change log or cover sheet fails this."""
    named = sum(1 for r in wide_rows if FIELD_NAME_RE.fullmatch(r["field_name"]))
    return bool(wide_rows) and named * 2 > len(wide_rows)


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
            # blank = nobody said: written as an empty cell, not as a direct mapping
            "transformation": tr, "is_direct_mapping": tr.lower() in ("direct mapping", "direct") if tr else "",
            "data_type": dt, "table_name": tb,
        })
    return out


def extract_wide(ws, tab, package):
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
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


SET_OPS = getattr(exp, "SetOperation", exp.Union)  # Union, Except, Intersect


def is_query(node) -> bool:
    while isinstance(node, exp.Subquery):
        node = node.this
    return isinstance(node, (exp.Select, SET_OPS))


def pick_statement(trees: list) -> int:
    """Index of the statement to analyse: the first SELECT that writes nothing, else the first SELECT, else the
    first statement with a SELECT inside, else 0 (a leading SET, USE or temp table is skipped)."""
    for wanted in (lambda t: is_query(t) and not t.find(exp.Into), is_query, lambda t: t.find(exp.Select) is not None):
        for i, t in enumerate(trees):
            if wanted(t):
                return i
    return 0


def parse_sql(sql: str, dialect: str, fallbacks: list):
    """Returns (statements, index of the one to analyse, dialect_used, error, note); statements is [] on failure."""
    errors = []
    for d in [dialect] + fallbacks:
        try:
            stmts = [s for s in sqlglot.parse(sql, read=d) if s is not None and s.key != "semicolon"]
            if stmts:
                return stmts, pick_statement(stmts), (d or "generic"), "", ""
        except Exception as e:  # sqlglot raises ParseError / TokenError
            errors.append(f"{d or 'generic'}: {(str(e).splitlines() or [repr(e)])[0][:200]}")
    parts = split_statements(sql)
    if len(parts) > 1:
        try:
            trees = [sqlglot.parse_one(p, read=dialect) for p in parts]
            return trees, pick_statement(trees), (dialect or "generic"), "", f"{len(parts)} statements pasted without ';'"
        except Exception as e:
            errors.append(f"split into {len(parts)} statements: {(str(e).splitlines() or [repr(e)])[0][:200]}")
    return [], 0, "", " | ".join(errors), ""


def first_select(node):
    """The SELECT whose list names the output columns; None when the statement does not start with one."""
    while isinstance(node, SET_OPS) or (isinstance(node, exp.Subquery) and is_query(node)):
        node = node.this
    return node if isinstance(node, exp.Select) else None


def label_of(proj, i: int) -> str:
    """Report label: the alias or column name; anything else gets a name that is unique in the report."""
    if isinstance(proj, (exp.Alias, exp.Column)) or is_star(proj):
        return proj.alias_or_name or f"column_{i}"
    return f"column_{i}"


def is_star(p) -> bool:
    return isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))


def has_star(sel) -> bool:
    return any(is_star(p) for p in sel.expressions)


def arg(node, name):
    """sqlglot >= 26 stores some args with a trailing underscore (from_, with_); older versions without."""
    return node.args.get(name + "_") or node.args.get(name)


def out_name(proj) -> str:
    """Name a projection gives its output column; '' when it has none that can be relied on."""
    while isinstance(proj, (exp.Cast, exp.Paren)):
        proj = proj.this
    return proj.alias_or_name if isinstance(proj, (exp.Alias, exp.Column, exp.Dot)) and not is_star(proj) else ""


def auto_names(proj) -> set:
    """Names a database might invent for a projection without one: Postgres calls max(x) 'max', Databricks calls
    doc:city 'city'."""
    while isinstance(proj, (exp.Cast, exp.Paren, exp.Window)):
        proj = proj.this
    if isinstance(proj, exp.Func) and not isinstance(proj, exp.Case) and "json" not in proj.key:
        return {proj.key, proj.sql_name().lower(), proj.name.lower()}
    return set(re.findall(r"\w+", proj.sql().lower()))


def own_select(node):
    return node.find_ancestor(exp.Select)


# Row generators that may return several columns from one projection, which shifts every later position
MULTI_COLUMN = tuple(getattr(exp, n) for n in ("Aliases", "Posexplode", "Inline", "Stack") if hasattr(exp, n))
# Unquoted words that are values of the session or the row number, not columns, when used bare
PSEUDO_COLUMNS = ORACLE_PSEUDO_COLUMNS | {
    "current_user", "session_user", "current_role", "current_schema", "current_catalog", "localtime",
    "localtimestamp", "sessiontimezone", "dbtimezone", "ora_rowscn", "connect_by_isleaf", "connect_by_iscycle"}
# datediff(day, a, b): a dialect that does not know the function parses the unit as a column
UNIT_FUNC_RE = re.compile(r"date|time|trunc|last_?day|next_?day|bucket|slice")
NOT_UNIT_FUNC_RE = re.compile(r"from|make|to_|parse")
UNIT_WORDS = set("""year years yyyy yyy yy y quarter quarters qq q month months mm m week weeks wk ww w isoweek iso_week day days
    dd d dayofyear doy dy weekday dayofweek dw dow isodow hour hours hh h minute minutes mi n second seconds ss s epoch
    millisecond milliseconds ms microsecond microseconds mcs us nanosecond nanoseconds ns monday tuesday wednesday thursday
    friday saturday sunday""".split())
TYPE_WORDS = set("""varchar nvarchar varchar2 char nchar text int integer bigint smallint tinyint decimal numeric number
    float real double money bit boolean date datetime datetime2 smalldatetime time timestamp""".split())
IMPLICIT_RECURSION = {"oracle", "tsql", "snowflake", "generic"}  # no RECURSIVE keyword needed
NESTED_FROM = {"redshift", "bigquery", "generic"}  # FROM orders o, o.items i reads a nested column
NO_WHOLE_ROWS = {"oracle", "tsql", "snowflake", "spark", "databricks"}
FILE_FORMATS = {"delta", "parquet", "iceberg", "orc", "avro", "json", "csv", "text", "binaryfile"}  # delta.`/mnt/x`
PROSE_TABLES = {"the", "this", "that", "these", "your", "our"}
WRITES = tuple(getattr(exp, n) for n in ("Insert", "Create", "Merge", "Update", "Delete", "Into", "Drop",
                                         "TruncateTable", "Alter", "Cache") if hasattr(exp, n))


def table_name(t) -> tuple:
    """(schema, name) of a Table node, or None for a function, stage, variable or the like."""
    parts = [p for p in (t.args.get("catalog"), t.args.get("db")) if isinstance(p, exp.Identifier)]
    this = t.this
    parts += list(this.flatten()) if isinstance(this, exp.Dot) else [this]
    if not all(isinstance(p, exp.Identifier) for p in parts):
        return None
    name = ("##" if this.args.get("global") else "#" if this.args.get("temporary") else "") + parts[-1].name
    no_schema = len(parts) == 1 or not (isinstance(this, exp.Dot) or t.db)  # db..table leaves the schema out
    return ("" if no_schema else parts[-2].name), name


def write_targets(tree) -> list:
    """Table nodes the statement writes to, in order."""
    out = []
    for w in tree.find_all(*WRITES):
        for part in [w.this] + list(w.args.get("tables") or []) + list(w.expressions if w.key == "truncatetable" else []):
            if isinstance(part, exp.Schema):
                part = part.this
            if isinstance(part, exp.Table):
                out.append(part)
    return out


def created_tables(stmts) -> set:
    """Lower-case (schema, name) of the tables and views made by CREATE, CACHE TABLE or SELECT ... INTO in stmts."""
    out = set()
    for s in stmts:
        for w in s.find_all(exp.Create, exp.Into, exp.Cache):
            t = w.this.this if isinstance(w.this, exp.Schema) else w.this
            name = table_name(t) if isinstance(t, exp.Table) else None
            if name and str(w.args.get("kind") or "TABLE").upper() in ("TABLE", "VIEW"):
                out.add((name[0].lower(), name[1].lower()))
    return out


class Cte:
    def __init__(self, node):
        alias = node.args.get("alias")
        ident = alias.this if alias is not None else None
        self.name = node.alias_or_name
        self.quoted = isinstance(ident, exp.Identifier) and bool(ident.args.get("quoted"))
        self.columns = [c.name.lower() for c in alias.columns] if alias is not None else []
        self.query = None  # filled in once the body has been read


class Query:
    """The output of a SELECT or set operation."""

    def __init__(self, parts, values, is_set, opaque):
        self.parts = parts    # every branch, left to right
        self.values = values  # the branches whose values reach the output: EXCEPT / INTERSECT keep the left one
        self.is_set = is_set
        self.opaque = opaque  # positions unknown


class Source:
    """One FROM item. kind: 'table' (table = schema.name), 'query' (query, plus an optional positional column
    list) or 'opaque' (columns = its complete column names when they are declared, else None)."""

    def __init__(self, kind, key="", table="", query=None, columns=None, aliased=False):
        self.kind, self.key, self.table, self.query = kind, key.lower(), table, query
        self.columns, self.aliased = columns, aliased
        self.pivot = None  # predicate: name -> may be a column the PIVOT made


class Scope:
    """One SELECT: what its FROM offers, and the scope a correlated reference falls back to."""

    def __init__(self, outer, sources=()):
        self.outer, self.sources = outer, list(sources)

    def enclosing(self):
        s = self.outer
        while s is not None:
            yield s
            s = s.outer


class Analyzer:
    """Traces output columns to schema.table.column. Anything that cannot be placed with certainty comes back
    as a '?'-prefixed ref: a missing ref is acceptable, a wrong one is not.

    Two steps. The constructor walks the statement once, top down, and gives every SELECT a Scope; names are
    looked up in the CTEs visible at that point, so an inner WITH never leaks out. Tracing then treats each
    output column of each query as a graph node whose edges are the columns it reads, and collects the leaves
    with a visited set: recursive CTEs end there, and a column used many times is expanded once."""

    def __init__(self, tree, dialects=("generic",), created=frozenset(), raw=""):
        self.implicit_recursion = bool(IMPLICIT_RECURSION & set(dialects))
        self.nested_from = bool(NESTED_FROM & set(dialects))
        self.oracle = "oracle" in dialects
        self.whole_rows = not NO_WHOLE_ROWS & set(dialects)
        self.created = created
        self.variables = {v.lower() for v in re.findall(r"@(\w+)", raw)}  # @x parses as abs(x) in some dialects
        self.not_read = {id(t) for t in write_targets(tree)}
        self.not_read |= {id(t) for h in tree.find_all(exp.Hint) for t in h.find_all(exp.Table)}  # /*+ broadcast(b) */
        self.scopes, self.selects, self.queries = {}, {}, {}
        self.built, self.tables, self.notes = set(), {}, []
        self._deps, self._names = {}, {}
        self.visit(tree, {}, None)

    # ---- step 1: scopes
    def note(self, text):
        text = text.replace(";", ",")
        if text not in self.notes:
            self.notes.append(text)

    def visit(self, node, ctes, scope):
        """Read every query and table below node that has not been read yet."""
        stack = [node]
        while stack:
            n = stack.pop()
            if is_query(n):
                if id(n) not in self.built:
                    self.read_query(n, ctes, scope)
                continue
            if isinstance(n, exp.Table):
                self.read_table(n, ctes)
            with_ = arg(n, "with")
            if with_ is not None:
                ctes = {**ctes, **self.read_with(with_, ctes, scope)}
            stack.extend(c for c in reversed(list(n.iter_expressions())) if not isinstance(c, exp.With))

    def read_with(self, with_, ctes, scope) -> dict:
        found = [(Cte(c), c) for c in with_.expressions]
        # RECURSIVE lets a CTE read the ones after it
        later = {c.name.lower(): c for c, _ in found} if with_.args.get("recursive") else {}
        new = {}
        for cte, node in found:
            name = cte.name.lower()
            plain = {**ctes, **{k: v for k, v in later.items() if k != name}, **new}
            # Only a later branch of a UNION can read the CTE itself; elsewhere the name means an outer table
            own = {**plain, name: cte} if later or self.implicit_recursion else plain
            if is_query(node.this):
                cte.query = self.read_query(node.this, plain, scope, own)
            else:
                self.visit(node.this, plain, scope)
            new[name] = cte
        return new

    def read_query(self, node, ctes, scope, later_ctes=None) -> Query:
        """later_ctes: the CTEs visible in every branch but the first (for recursive CTEs)."""
        parts, values, is_set, opaque = [], [], False, False
        stack = [(node, True, ctes, ctes if later_ctes is None else later_ctes)]
        while stack:
            n, has_values, first, later = stack.pop()
            self.built.add(id(n))
            env = later if parts else first
            if isinstance(n, exp.Select):
                parts.append(n)
                if has_values:
                    values.append(n)
                self.read_select(n, env, scope)
                continue
            with_ = arg(n, "with")
            if with_ is not None:
                new = self.read_with(with_, env, scope)
                first, later, env = {**first, **new}, {**later, **new}, {**env, **new}
            if is_query(n):
                for c in n.iter_expressions():  # ORDER BY, LIMIT
                    if c is not n.this and c is not n.expression and not isinstance(c, exp.With):
                        self.visit(c, env, scope)
            if isinstance(n, SET_OPS):
                is_set = True
                opaque = opaque or any(n.args.get(k) for k in ("by_name", "side", "kind", "on"))
                left_only = isinstance(n, (exp.Except, exp.Intersect))
                stack.append((n.expression, has_values and not left_only, first, later))
                stack.append((n.this, has_values, first, later))
            elif isinstance(n, exp.Subquery) and is_query(n):
                stack.append((n.this, has_values, first, later))
            else:
                parts.append(None)
                opaque = True
                self.visit(n, env, scope)
        if is_set and any(p is None or any(is_star(e) or isinstance(e, MULTI_COLUMN) for e in p.expressions)
                          for p in parts):
            opaque = True
        q = Query(parts, values, is_set, opaque)
        self.queries[id(q)] = q
        return q

    def read_select(self, sel, ctes, outer):
        with_ = arg(sel, "with")
        if with_ is not None:
            ctes = {**ctes, **self.read_with(with_, ctes, outer)}
        scope = Scope(outer)
        self.scopes[id(sel)], self.selects[id(sel)] = scope, sel
        frm = get_from(sel)
        for item in ([frm] if frm is not None else []) + list(sel.args.get("joins") or []):
            self.read_source(item.this, scope, ctes)
        for item in sel.args.get("laterals") or []:
            self.read_source(item, scope, ctes)
        for child in sel.iter_expressions():
            if not isinstance(child, exp.With):
                self.visit(child, ctes, scope)

    def read_source(self, item, scope, ctes):
        alias = item.args.get("alias")
        key = item.alias or ""
        columns = [c.name.lower() for c in alias.columns] if isinstance(alias, exp.TableAlias) else []
        pivots = item.args.get("pivots") or []
        if isinstance(item, exp.Subquery) and not key and not pivots and isinstance(item.this, (exp.Table, exp.Subquery)):
            self.read_source(item.this, scope, ctes)  # FROM (a JOIN b ON ...): both names stay visible
        else:
            first = not scope.sources
            src = self.source_of(item, key, columns, scope, ctes)
            if pivots:
                names = [p.alias for p in pivots if p.alias]
                if names:
                    src.key = names[-1].lower()
                # After a join, some dialects pivot the joined rows, not this table
                src.pivot = pivot_test(pivots) if first else (lambda name: True)
            scope.sources.append(src)
        for j in list(item.args.get("joins") or []) + list(item.args.get("laterals") or []):
            self.read_source(j.this if isinstance(j, exp.Join) else j, scope, ctes)

    def source_of(self, item, key, columns, scope, ctes) -> Source:
        if isinstance(item, exp.Table):
            kind, val = self.read_table(item, ctes, scope)
            name = key or item.name
            if kind == "cte":
                # A shorter list on the table alias leaves the CTE's own names behind it: not worth guessing
                if columns and val.columns:
                    return Source("opaque", name, aliased=bool(key))
                return Source("query", name, query=val, columns=columns or val.columns, aliased=bool(key))
            if kind == "table" and not columns:
                return Source("table", name, table=val, aliased=bool(key))
            return Source("opaque", name, aliased=bool(key))
        if isinstance(item, exp.Subquery) and is_query(item):
            # Some BI tools write derived tables as ( ... ) "alias"("c1", "c2", ...): columns are positional.
            # A derived table cannot see its neighbours, only what encloses the whole SELECT.
            return Source("query", key, query=self.read_query(item, ctes, scope.outer), columns=columns, aliased=True)
        if isinstance(item, exp.Lateral):
            if is_query(item.this):  # LATERAL and APPLY see the sources before them
                q = self.read_query(item.this, ctes, Scope(scope.outer, scope.sources))
                return Source("query", key, query=q, columns=columns, aliased=True)
            if columns and (item.args.get("view") or isinstance(item.this, exp.Explode)):
                return Source("opaque", key, columns=set(columns), aliased=True)
        return Source("opaque", key, aliased=True)

    def read_table(self, t, ctes, scope=None) -> tuple:
        """('table', 'schema.name') | ('cte', Cte) | ('opaque', None). Only 'table' is listed as a table read."""
        if id(t) not in self.tables:
            self.tables[id(t)] = self.classify_table(t, ctes, scope)
        return self.tables[id(t)]

    def classify_table(self, t, ctes, scope) -> tuple:
        opaque = ("opaque", None)
        parts = table_name(t)
        if id(t) in self.not_read or parts is None:
            return opaque
        schema, name = parts
        full = ".".join(p for p in parts if p)
        if not schema and not t.catalog:
            cte = ctes.get(name.lower())
            if cte is not None:
                if (cte.quoted or t.this.args.get("quoted")) and cte.name != name:
                    self.note(f"{name} may or may not be the CTE of that name in another case")
                    return opaque
                return "cte", cte
        if any(name.lower() == n and (not s or not schema or s == schema.lower()) for s, n in self.created):
            self.note(f"reads {full}, created by an earlier statement")
            return opaque
        if name.startswith("#"):
            self.note(f"reads temporary table {name}")
            return opaque
        if "/" in name and schema.lower() in FILE_FORMATS:
            self.note("reads files by path, not a table")
            return opaque
        if "." in name or "." in schema or ";" in full:
            self.note(f"table name with a dot or semicolon not listed: \"{schema}\".\"{name}\"" if schema
                      else f"table name with a dot or semicolon not listed: \"{name}\"")
            return opaque
        if self.nested_from and scope is not None:
            head = (t.catalog or t.db).lower()
            if head and any(s.key == head for s in scope.sources):
                path = ".".join(p for p in (t.catalog, t.db, t.name) if p)
                self.note(f"{path} read as a nested column of {head}, not as a table")
                return opaque
        return "table", full

    # ---- step 2: what each output column reads
    def names(self, sel) -> dict:
        """lower-case output name -> positions."""
        if id(sel) not in self._names:
            out = {}
            for i, p in enumerate(sel.expressions):
                if isinstance(p, MULTI_COLUMN):
                    for e in p.expressions:
                        out.setdefault(e.name.lower(), []).extend([i, i])  # known, but at no single position
                elif out_name(p):
                    out.setdefault(out_name(p).lower(), []).append(i)
            self._names[id(sel)] = out
        return self._names[id(sel)]

    def query_of(self, src):
        return src.query.query if isinstance(src.query, Cte) else src.query

    def at(self, q, pos):
        """Graph node for the output column of q at a position, or None."""
        if q.is_set:
            return None if q.opaque else ("set", id(q), pos)
        sel = q.parts[0]
        if sel is None or pos >= len(sel.expressions) or any(
                is_star(p) or isinstance(p, MULTI_COLUMN) for p in sel.expressions[:pos + 1]):
            return None
        return ("item", id(sel), pos)

    def explicit(self, src, name):
        """Graph node for a column that src (before any PIVOT) certainly has under this name, or None."""
        q = self.query_of(src) if src.kind == "query" else None
        if q is None or q.parts[0] is None or (q.is_set and q.opaque):
            return None
        if src.columns:
            return self.at(q, src.columns.index(name)) if src.columns.count(name) == 1 else None
        hits = self.names(q.parts[0]).get(name, [])
        if len(hits) != 1:
            return None
        return ("set", id(q), hits[0]) if q.is_set else ("item", id(q.parts[0]), hits[0])

    def may_have(self, src, name) -> bool:
        """False only when src certainly has no column of this name."""
        if src.kind == "opaque" and src.columns is not None:
            return name in src.columns
        q = self.query_of(src) if src.kind == "query" else None
        if q is None or src.pivot is not None or src.columns or q.opaque or q.parts[0] is None or has_star(q.parts[0]):
            return True
        sel = q.parts[0]
        return name in self.names(sel) or any(name in auto_names(p) for p in sel.expressions if not out_name(p))

    def lookup(self, src, name):
        """Graph node or ref for column `name` of src; None when it cannot be placed."""
        lname = name.lower()
        if src.pivot is not None and src.pivot(lname):
            return None
        if src.kind == "table":
            ref = f"{src.table}.{name}"
            return ref if not re.search(r"[.;\n]", name) else "?" + ref.replace(";", ",")
        if src.kind == "opaque":
            return None
        hit = self.explicit(src, lname)
        if hit is not None or src.columns:
            return hit
        q = self.query_of(src)
        if q is None or q.is_set or q.parts[0] is None or lname in self.names(q.parts[0]):
            return None
        return ("star", id(q.parts[0]), name) if has_star(q.parts[0]) else None

    def only_source(self, scope, name):
        """The one source an unqualified name can come from; None with several candidates."""
        found = [s for s in scope.sources
                 if not (s.kind == "opaque" and s.columns is not None and not self.may_have(s, name))]
        return found[0] if len(found) == 1 else None

    def star_column(self, sel, name):
        """Trace a name that only the * of a SELECT can supply."""
        lname, scope = name.lower(), self.scopes[id(sel)]
        stars = [p for p in sel.expressions if is_star(p)]
        if len(stars) != 1:
            return None
        # * EXCEPT / REPLACE / RENAME: every name mentioned there changes meaning or disappears
        if any(i.name.lower() == lname for i in stars[0].find_all(exp.Identifier) if i is not stars[0].args.get("table")):
            return None
        if any(lname in auto_names(p) for p in sel.expressions if not is_star(p) and not out_name(p)):
            return None
        qualifier = stars[0].table.lower() if isinstance(stars[0], exp.Column) else ""
        if qualifier:
            hits = [s for s in scope.sources if s.key == qualifier]
            src = hits[0] if len(hits) == 1 and not stars[0].db else None
        else:
            src = self.only_source(scope, lname)
        return self.lookup(src, name) if src is not None else None

    def is_select_alias(self, sel, col, src) -> bool:
        """True when an unqualified name may mean another projection's alias rather than a column of src.
        A real column wins over an alias, so it is settled when the alias's own expression reads that column."""
        name = col.name.lower()
        own = col
        while own.parent is not None and own.parent is not sel:
            own = own.parent
        aliased = [p for p in sel.expressions if isinstance(p, exp.Alias) and p.alias.lower() == name]
        others = [p for p in aliased if p is not own]
        for p in others:
            for c in p.find_all(exp.Column):
                if c.name.lower() == name and own_select(c) is sel and (
                        c.table.lower() == src.key if c.table else len(aliased) == 1):
                    return False
        return bool(others)

    def resolve(self, col):
        """Graph node or ref for a Column, in the SELECT it sits in."""
        if not isinstance(col, exp.Column):
            return f"?${col.name}"
        name, lname, q = col.name, col.name.lower(), col.table.lower()
        unknown = "?" + (f"{col.table}." if q else "") + name.replace(";", ",")
        sel = own_select(col)
        scope = self.scopes.get(id(sel))
        if scope is None or isinstance(col.this, exp.Star):
            return unknown
        if q:
            for s in [scope] + list(scope.enclosing()):
                found = [x for x in s.sources if x.key == q]
                if found:
                    break
            else:
                return unknown
            if col.db:  # schema.table.column, or a nested field; only the first is traced
                want = f"{col.db}.{col.table}".lower()
                found = [x for x in found if x.kind == "table" and x.table.lower() == want and not col.catalog]
            return (self.lookup(found[0], name) if len(found) == 1 else None) or unknown
        src = self.only_source(scope, lname)
        if src is not None and src.pivot is None:
            hit = self.explicit(src, lname)
            if hit is not None:
                return hit
        if not col.this.args.get("quoted"):
            # LEVEL is an ordinary name outside a hierarchical query
            if (lname in PSEUDO_COLUMNS and (lname != "level" or self.oracle or sel.args.get("connect"))) \
                    or lname.startswith("metadata$"):
                return f"(pseudo-column) {name.upper()}"
            if (lname in self.variables and not isinstance(col.parent, (exp.Select, exp.Alias))) or is_keyword_argument(col):
                return unknown
        if src is None or any(self.may_have(x, lname) for s in scope.enclosing() for x in s.sources):
            return unknown
        if self.whole_rows and src.aliased and src.key == lname:  # SELECT o FROM orders o is the whole row
            return unknown
        if self.is_select_alias(sel, col, src):
            return unknown
        return self.lookup(src, name) or unknown

    def deps(self, node) -> tuple:
        """(what the graph node reads: nodes and refs, aggregate functions in its expression)."""
        if node not in self._deps:
            kind, key, what = node
            if kind == "item":
                proj = self.selects[key].expressions[what]
                self._deps[node] = [self.resolve(c) for c in read_columns(proj)], agg_names(proj)
            elif kind == "set":
                parts = self.queries[key].values
                self._deps[node] = [("item", id(p), what) if what < len(p.expressions) else f"?column_{what + 1}"
                                    for p in parts], set()
            else:
                self._deps[node] = [self.star_column(self.selects[key], what) or f"?{what}"], set()
        return self._deps[node]

    def refs(self, proj, aggs: set) -> list:
        """Resolved refs of every column a projection reads, at any depth. Adds the aggregates met on the way."""
        out = {}
        for col in read_columns(proj):
            found, seen, stack = {}, set(), [self.resolve(col)]
            while stack:
                d = stack.pop()
                if isinstance(d, str):
                    found[d] = None
                elif d not in seen:
                    seen.add(d)
                    reads, functions = self.deps(d)
                    aggs.update(functions)
                    stack.extend(reversed(reads))
            out.update(found or {"?" + (f"{col.table}." if col.table else "") + col.name.replace(";", ","): None})
        return list(out)


def agg_names(proj) -> set:
    return {f.key.upper() for f in proj.find_all(exp.AggFunc)}


def is_keyword_argument(col) -> bool:
    """A date part or type name that the dialect in use read as a column: datediff(day, ...), convert(varchar, ...)."""
    word, f = col.name.lower(), col.parent
    while isinstance(f, (exp.Cast, exp.Paren)):
        f = f.parent
    if not isinstance(f, exp.Func) or len(list(f.iter_expressions())) < 2:
        return False
    fname = f.name.lower() if isinstance(f, exp.Anonymous) else f.sql_name().lower()
    if word in TYPE_WORDS and "convert" in fname:
        return True
    unit = f.args.get("unit")
    if unit is not None and unit.name.lower() in UNIT_WORDS:  # the function has its unit: this is a real column
        return False
    return word in UNIT_WORDS and bool(UNIT_FUNC_RE.search(fname)) and not NOT_UNIT_FUNC_RE.search(fname)


def pivot_test(pivots):
    """Predicate: may this lower-case name be a column that the PIVOT / UNPIVOT made? A generated PIVOT column
    always contains its IN value or that value's alias; UNPIVOT names its new columns."""
    unsure = lambda name: True
    if len(pivots) != 1:
        return unsure
    p = pivots[0]
    alias, fields = p.args.get("alias"), p.args.get("fields") or []
    if not fields or (isinstance(alias, exp.TableAlias) and alias.columns) or not all(isinstance(f, exp.In) for f in fields):
        return unsure
    if p.args.get("unpivot"):
        made = {i.name.lower() for part in list(p.expressions) + [f.this for f in fields] for i in part.find_all(exp.Identifier)}
        return lambda name: name in made
    squash = lambda s: re.sub(r"\W|_", "", s.lower())
    marks = set()
    for v in [e for f in fields for e in f.expressions] or [None]:
        texts = [v.alias] if isinstance(v, exp.Alias) else []
        v = v.this if isinstance(v, exp.Alias) else v
        if isinstance(v, (exp.Literal, exp.Column)):
            texts.append(v.name)
        elif not texts:
            return unsure
        if not all(squash(t) for t in texts):
            return unsure
        marks.update(squash(t) for t in texts)
    return lambda name: any(m in squash(name) for m in marks)


def read_columns(expr) -> list:
    """Columns an expression reads, breadth first. Inside a subquery that includes its filters and joins, but not
    the select list of a derived table or CTE: those columns count only when something reads them."""
    out, queue, windows = [], deque([(expr, False)]), set()
    while queue:
        n, in_from = queue.popleft()
        if isinstance(n, exp.Column) or (isinstance(n, exp.Parameter) and isinstance(n.this, exp.Literal)):
            out.append(n)  # $1 is a column by position in Snowflake
        elif isinstance(n, exp.Star):  # names in * EXCEPT (...) are not read
            continue
        else:
            if isinstance(n, exp.Window) and n.alias:  # OVER w: the WINDOW clause holds its columns
                sel = own_select(n)
                for w in (sel.args.get("windows") or []) if sel is not None else []:
                    if w.name.lower() == n.alias.lower() and id(w) not in windows:
                        windows.add(id(w))
                        queue.append((w, False))
            is_set = isinstance(n, SET_OPS)
            wraps_query = isinstance(n, exp.Subquery) and is_query(n)
            for key, val in n.args.items():
                key = key.rstrip("_")
                if key in ("hint", "hints") or (key == "expressions" and in_from and isinstance(n, exp.Select)) \
                        or (is_set and key not in ("this", "expression", "with")) \
                        or (wraps_query and key in ("order", "limit", "offset")):  # ORDER BY there names outputs
                    continue
                below = key in ("from", "joins", "laterals", "with") or (
                    in_from and (key == "this" or is_set or isinstance(n, exp.With))
                    and isinstance(n, (exp.From, exp.Join, exp.With, exp.CTE, exp.Subquery, exp.Lateral) + (SET_OPS,)))
                for c in val if isinstance(val, list) else [val]:
                    if isinstance(c, exp.Expression):
                        queue.append((c, below))
    return out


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
    out, stack = [], [cond]
    while stack:
        c = stack.pop()
        if isinstance(c, exp.Paren) and isinstance(c.this, exp.And):
            c = c.this
        if isinstance(c, exp.And):
            stack += [c.right, c.left]
        else:
            out.append(c)
    return out


TABLE_REF_RE = re.compile(r'\b(?:from|join)\s+((?:"?\w+"?\s*\.\s*){1,2}"?\w+"?)(?!["\w]|\s*\()', re.I)
BARE_TABLE_RE = re.compile(r'\b(?:from|join)\s+(?!select\b|lateral\b|unnest\b)"?([^\W\d]\w*)"?(?!["\w]|\s*[.(])', re.I)
CTE_NAME_RE = re.compile(r'"?(\w+)"?\s*(?:\([^()]*\)\s*)?\bas\s*(?:(?:not\s+)?materialized\s*)?\(', re.I)
STRING_OR_COMMENT_RE = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.S)
# extract(year from o.dt), trim(both from x), a is distinct from b: FROM without a table
NOT_A_FROM_RE = re.compile(r"(?:\b(?:extract|trim|substring|overlay)\s*\([^()]*|\bdistinct\s+)$", re.I)


def tables_in_text(sql) -> tuple:
    """(schema-qualified names after FROM / JOIN, whether names without a schema were seen too)."""
    text = STRING_OR_COMMENT_RE.sub(lambda m: "''" if m.group(0).startswith("'") else " ", sql)
    text = re.sub(r"[\[`](\w+)[\]`]", r'"\1"', text)  # [dbo].[orders], `db`.`orders`
    real = lambda m: not NOT_A_FROM_RE.search(text[max(0, m.start() - 200):m.start()])
    ctes = {c.lower() for c in CTE_NAME_RE.findall(text)}
    bare = any(real(m) and m.group(1).lower() not in ctes for m in BARE_TABLE_RE.finditer(text))
    return [m.group(1) for m in TABLE_REF_RE.finditer(text) if real(m)], bare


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
                cols.append({"tab": tab, "report_name": report, "ordinal": i, "report_label": label_of(proj, i),
                             "expression": body.sql(dialect=dialect)[:2000],
                             "is_passthrough": isinstance(body, exp.Column), "source_columns": "",
                             "source_tables": "", "aggregations": "; ".join(sorted(
                                 {f.key.upper() for f in proj.find_all(exp.AggFunc)})),
                             "unresolved": "partial"})
        except Exception:
            pass
    seen = set()
    named, bare = tables_in_text(sql)
    for t in named:
        full = ".".join(p.strip().strip('"') for p in t.split("."))
        full = ".".join(full.split(".")[-2:])
        if full.lower() not in seen:
            seen.add(full.lower())
            tables.append({"tab": tab, "report_name": report, "table": full, "alias": ""})
    return cols, tables, bare


def empty_record(tab, report, raw, status, notes) -> dict:
    return {"tab": tab, "report_name": report, "sql_status": status, "status_note": "; ".join(notes),
            "sql_length": len(raw), "dialect_used": "", "statements": 0, "parse_error": "",
            "has_union": False, "has_subquery": False, "has_cte": False, "n_tables": 0,
            "tables": "", "n_output_columns": 0, "n_joins": 0, "n_filters": 0,
            "has_aggregation": False, "group_by": "", "not_analysed": ""}


def analyse_report(tab, report, raw, dialect, fallbacks):
    """Returns (report record, column rows, table rows, join rows, filter rows)."""
    status, sql, notes = prepare_sql(raw)
    if status in ("missing", "no_sql"):
        rec = empty_record(tab, report, raw, status, notes)
        rec["not_analysed"] = "no SQL to analyse"
        return rec, [], [], [], []
    stmts, picked, d_used, err, pnote = parse_sql(sql, dialect, fallbacks)
    if pnote:
        notes.append(pnote)
    if stmts:
        try:
            return analyse_tree(tab, report, raw, dialect, status, list(notes), stmts, picked, d_used)
        except Exception as e:  # one statement must not stop the workbook (RecursionError on very deep SQL)
            err = f"analysis failed: {type(e).__name__}: {str(e)[:150]}"
    rec = empty_record(tab, report, raw, "parse_error" if status == "ok" else status, notes)
    rec["parse_error"] = err
    rec["not_analysed"] = "SQL could not be parsed: only output labels and tables seen before the error"
    cols, tables, bare = partial_analysis(tab, report, sql, dialect)
    if bare:
        rec["not_analysed"] += "; tables named without a schema were not collected"
    if cols or tables:
        rec["status_note"] += "; partial: output labels and tables seen before the error / cut-off"
        rec["n_output_columns"], rec["n_tables"] = len(cols), len({t["table"].lower() for t in tables})
        rec["tables"] = "; ".join(sorted({t["table"] for t in tables}))
    return rec, cols, tables, [], []


def analyse_tree(tab, report, raw, dialect, status, notes, stmts, picked, d_used):
    """analyse_report for SQL that parsed."""
    tree, n_stmts = stmts[picked], len(stmts)
    cols, tables, joins, filters = [], [], [], []
    if d_used != (dialect or "generic"):
        notes.append(f"parsed with fallback dialect {d_used}")
    rec = empty_record(tab, report, raw, status, notes)
    an = None if isinstance(tree, exp.Command) else Analyzer(
        tree, {dialect or "generic", d_used}, created_tables(stmts[:picked]), raw)
    # Prose can parse: "Show orders with region", "Select region from the dropdown"
    if an is None or any(an.read_table(t, {}) == ("table", t.name) and t.name.lower() in PROSE_TABLES
                         for t in tree.find_all(exp.Table)):
        rec["sql_status"], rec["status_note"], rec["not_analysed"] = "no_sql", raw[:120], "no SQL to analyse"
        return rec, cols, tables, joins, filters
    rec["dialect_used"], rec["statements"] = d_used, n_stmts
    reasons = []
    if status == "truncated":
        reasons.append("SQL cut off at the cell limit")
    if n_stmts > 1:
        reasons.append(f"analysed statement {picked + 1} of {n_stmts}, the other {n_stmts - 1} ignored" if picked
                       else f"{n_stmts - 1} further statement(s) ignored")
    rec["has_union"] = bool(list(tree.find_all(SET_OPS)))
    rec["has_subquery"] = bool(list(tree.find_all(exp.Subquery)))
    rec["has_cte"] = tree.find(exp.CTE) is not None

    # tables read (CTE references and write targets excluded)
    seen = set()
    for t in tree.find_all(exp.Table):
        kind, full = an.read_table(t, {})
        key = (str(full).lower(), (t.alias_or_name or "").lower())
        if kind != "table" or key in seen:
            continue
        seen.add(key)
        tables.append({"tab": tab, "report_name": report, "table": full, "alias": t.alias_or_name})
    rec["n_tables"] = len({t["table"].lower() for t in tables})
    rec["tables"] = "; ".join(sorted({t["table"] for t in tables}))
    if not tables:
        reasons.append("no tables found")
    if not is_query(tree):
        reasons.append("not a SELECT statement")
    if tree.find(*WRITES):
        names = [".".join(p for p in table_name(t) or () if p) for t in write_targets(tree)]
        names = list(dict.fromkeys(n.replace(";", ",") for n in names if n))
        reasons.append("the statement writes" + (f" to {', '.join(names)}" if names else ""))
    reasons += an.notes

    # output columns = first branch of the outermost query (labels shown in the report)
    outer = first_select(tree)
    top = tree.unnest() if isinstance(tree, exp.Subquery) else tree
    if isinstance(top, SET_OPS):
        reasons.append("set operation: columns of the other branches not traced")
    if outer is not None:
        for i, proj in enumerate(outer.expressions, start=1):
            aggs = agg_names(proj)
            srcs = an.refs(proj, aggs)
            body = proj.this if isinstance(proj, exp.Alias) else proj
            cols.append({
                "tab": tab, "report_name": report, "ordinal": i, "report_label": label_of(proj, i),
                "expression": body.sql(dialect=dialect)[:2000],
                "is_passthrough": isinstance(body, exp.Column),
                "source_columns": "; ".join(dict.fromkeys(srcs)),
                "source_tables": "; ".join(dict.fromkeys(s.rsplit(".", 1)[0] for s in srcs if not s.startswith(("?", "(")))),
                "aggregations": "; ".join(sorted(aggs)), "unresolved": any(s.startswith("?") for s in srcs),
            })
        gb = outer.args.get("group")
        rec["group_by"] = "; ".join(e.sql(dialect=dialect) for e in gb.expressions)[:2000] if gb else ""
    rec["n_output_columns"] = len(cols)
    if outer is not None and not cols:
        reasons.append("no output columns found")
    if outer is not None and has_star(outer):
        reasons.append("SELECT * not expanded")
    rec["not_analysed"] = "; ".join(reasons)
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

    def read_tab(ws):
        nonlocal mappings, wide, rcols, rtabs, rjoins, rfilters
        first = next(ws.iter_rows(values_only=True, max_row=1), ())
        header = [clean(c) for c in first]
        kind = classify(header)
        tab_l = ws.title.strip().lower()
        package = tab_to_package.get(tab_l, "")
        if kind == "row_mapping":
            rows = extract_row_mapping(ws, ws.title, package)
            mappings += rows
            tab_summary[ws.title] = {"kind": "project (row layout)", "package": package, "rows": len(rows)}
        elif kind == "other":
            rows = extract_wide(ws, ws.title, package)
            # a tab named in the config is a table list because someone said so; any other has to look like one
            if not package and not looks_like_table_list(rows):
                tab_summary[ws.title] = {"kind": "unrecognised" if rows else "empty", "cells": len(rows)}
                if rows:
                    issues.append({"tab": ws.title, "report_seq": "", "report_name": "", "issue": "unrecognised_tab",
                                   "detail": "not a query, mapping or table-list tab; if it lists tables, "
                                             "add it to tab_to_package in --config"})
                print(f"[SKIP] {ws.title}: {tab_summary[ws.title]}")
                return
            wide += rows
            tab_summary[ws.title] = {"kind": "project (wide layout)" if package else "inventory (wide layout)",
                                     "package": package, "tables": len({r["table_name"] for r in rows}),
                                     "fields": len(rows)}
        else:
            dialect, fallbacks = query_tab_dialect.get(tab_l, default_dialect)
            irep = header_index(header, "report name")
            isql = next((i for i, h in enumerate(header) if i != irep and h), 1)
            # the whole tab name plus a hash: tabs that share a first word must not share a folder
            sql_dir = out / "report_sql" / f"{slug(ws.title.lower(), 40)}_{hashlib.sha1(ws.title.encode('utf-8')).hexdigest()[:6]}"
            if not a.no_sql_files:
                long_path(sql_dir).mkdir(parents=True, exist_ok=True)
            n = 0
            for xl_row, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                name = clean(r[irep]) if irep < len(r) else ""
                raw = clean(r[isql]) if isql < len(r) else ""
                if not name:
                    if raw:
                        issues.append({"tab": ws.title, "report_seq": "", "report_name": "",
                                       "issue": "missing_report_name", "detail": f"Excel row {xl_row} has SQL but no report name"})
                    continue
                n += 1
                rec, cols, tabs, joins, filters = analyse_report(ws.title, name, raw, dialect, fallbacks)
                rec["report_seq"] = n
                # report names can repeat on a tab, so the per-report rows carry the number too
                for row in cols + tabs + joins + filters:
                    row["report_seq"] = n
                reports.append(rec)
                rcols += cols; rtabs += tabs; rjoins += joins; rfilters += filters
                if rec["sql_status"] != "ok" or any(c["unresolved"] for c in cols):
                    issues.append({"tab": ws.title, "report_seq": n, "report_name": name,
                                   "issue": rec["sql_status"] if rec["sql_status"] != "ok" else "unresolved_columns",
                                   "detail": rec["parse_error"] or rec["status_note"] or
                                             "; ".join(c["report_label"] for c in cols if c["unresolved"])[:500]})
                if rec["sql_status"] == "ok" and rec["not_analysed"]:
                    issues.append({"tab": ws.title, "report_seq": n, "report_name": name,
                                   "issue": "not_fully_analysed", "detail": rec["not_analysed"]})
                if raw and not a.no_sql_files and rec["sql_status"] != "no_sql":
                    if not write_text_safely(sql_dir / f"{n:03d}_{slug(name, 40)}.sql", raw):
                        print(f"[WARN] could not write SQL file for {ws.title} #{n} (file locked)", file=sys.stderr)
            st = Counter(x["sql_status"] for x in reports if x["tab"] == ws.title)
            tab_summary[ws.title] = {"kind": "query", "dialect": dialect, "reports": n, "sql_status": dict(st)}
        print(f"[OK] {ws.title}: {tab_summary[ws.title]}")

    failed = 0
    for ws in wb.worksheets:
        collected = (mappings, wide, reports, rcols, rtabs, rjoins, rfilters, issues)
        before = [len(x) for x in collected]
        try:
            read_tab(ws)
        except Exception as e:  # one unreadable tab must not cost the rest of the workbook
            for rows, n in zip(collected, before):
                del rows[n:]  # no half-read tab in the output
            failed += 1
            detail = f"{type(e).__name__}: {e}"[:500]
            tab_summary[ws.title] = {"kind": "error", "detail": detail}
            issues.append({"tab": ws.title, "report_seq": "", "report_name": "", "issue": "tab_error", "detail": detail})
            print(f"[ERROR] {ws.title}: not read, left out of every CSV ({detail})", file=sys.stderr)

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
               "n_output_columns", "n_joins", "n_filters", "has_aggregation", "group_by", "not_analysed"])
    write_csv(out / "sttm_report_columns.csv", rcols,
              ["tab", "report_seq", "report_name", "ordinal", "report_label", "expression", "is_passthrough",
               "source_columns", "source_tables", "aggregations", "unresolved"])
    write_csv(out / "sttm_report_tables.csv", rtabs, ["tab", "report_seq", "report_name", "table", "alias"])
    write_csv(out / "sttm_report_joins.csv", rjoins,
              ["tab", "report_seq", "report_name", "scope", "join_type", "left_source", "right_source", "on_condition"])
    write_csv(out / "sttm_report_filters.csv", rfilters,
              ["tab", "report_seq", "report_name", "scope", "clause", "predicate", "columns"])
    write_csv(out / "sttm_issues.csv", issues, ["tab", "report_seq", "report_name", "issue", "detail"])
    summary = {"workbook": str(a.workbook), "tabs": tab_summary,
               "totals": {"field_mappings": len(mappings), "wide_fields": len(wide), "reports": len(reports),
                          "report_columns": len(rcols), "joins": len(rjoins), "filters": len(rfilters),
                          "issues": dict(Counter(i["issue"] for i in issues))}}
    long_path(out / "sttm_extract_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["totals"], indent=2))
    if failed:
        print(f"[ERROR] {failed} of {len(wb.worksheets)} tabs could not be read; the others were written", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
