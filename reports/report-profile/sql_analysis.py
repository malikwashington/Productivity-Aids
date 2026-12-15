"""SQL structure analysis shared by profile_reports.py (sqlglot).

For one SQL statement: tables, output columns traced to physical columns through derived tables / CTEs, joins,
WHERE / HAVING predicates, GROUP BY and aggregations; flags missing, non-SQL, truncated or unparseable SQL and
falls back to a partial analysis (output labels and tables seen before the error).
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

try:
    import sqlglot
    from sqlglot import exp
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"Missing dependency: {e}. Run: python -m pip install --user sqlglot")

EXCEL_CELL_LIMIT = 32767   # SQL copied out of a spreadsheet cell is cut off here
# Unqualified names that are not columns in the source dialect. Redshift reads like postgres when it falls back.
PSEUDO_COLUMNS = {
    "oracle": {"rownum", "rowid", "sysdate", "systimestamp", "level", "user"},
    "postgres": {"user"},
    "redshift": {"user", "sysdate"},
}


def long_path(p: Path) -> Path:
    """Windows paths over 260 chars need the \\\\?\\ prefix (deep folders, e.g. synced drives)."""
    if os.name == "nt":
        s = str(p.resolve())
        return Path(s if s.startswith("\\\\?\\") else "\\\\?\\" + s)
    return p


def write_text_safely(path: Path, text: str, attempts: int = 4) -> bool:
    """Skip unchanged files and retry briefly: OneDrive sync can hold a lock on files it is uploading."""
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


LABEL_PREFIX_RE = re.compile(r"^\s*([A-Za-z][\w \-]{0,60}?)\s*:\s*(?=(select|with)\b)", re.I)


def code_only(sql: str, blank_quotes: bool = True) -> tuple[str, bool]:
    """(sql with -- / /* */ comments and, unless blank_quotes is False, quoted text blanked to spaces,
    inside-a-quote-at-end).

    Same length as the input, so positions carry over. The newline that ends a -- comment is kept."""
    out, quote, i, n = list(sql), None, 0, len(sql)
    while i < n:
        ch = sql[i]
        if quote:
            if blank_quotes:
                out[i] = " "
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            if blank_quotes:
                out[i] = " "
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out[i:end] = " " * (end - i)
            i = end
            continue
        i += 1
    return "".join(out), quote is not None


def balance(sql: str) -> tuple[int, bool]:
    """(open-paren excess, inside-a-quote-at-end) ignoring parens inside quotes and comments."""
    code, open_quote = code_only(sql)
    return code.count("(") - code.count(")"), open_quote


def split_statements(sql: str) -> list[str]:
    """Split SQL pasted back-to-back without ';' at top-level lines that start with SELECT / WITH."""
    code, _ = code_only(sql)
    parts, start, depth = [], 0, 0
    for i, ch in enumerate(code):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "\n" and depth == 0 and re.match(r"\s*(select|with)\b", code[i + 1:i + 12], re.I):
            if sql[start:i].strip():
                parts.append(sql[start:i])
                start = i + 1
    parts.append(sql[start:])
    return [p for p in parts if p.strip()]


def prepare_sql(raw: str, from_spreadsheet: bool = False) -> tuple[str, str, list[str]]:
    """Returns (status, sql_to_parse, notes). Status: missing | no_sql | truncated | ok.

    `truncated` is only given to SQL copied out of a spreadsheet cell (from_spreadsheet=True), which is cut
    at 32,767 characters; a .sql file has no such limit, and SQL that does not parse gets parse_error."""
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
    if not from_spreadsheet:
        return "ok", sql, notes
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
    def __init__(self, tree, dialect: str | None = None):
        self.tree = tree
        self.pseudo_columns = PSEUDO_COLUMNS.get(dialect or "", set())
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
                # BI tools often write derived tables as ( ... ) "alias"("c1", "c2", ...): columns are positional
                alias = it.args.get("alias")
                col_list = [c.name.lower() for c in alias.columns] if alias is not None else []
                out[(it.alias_or_name or "").lower()] = ("derived", it.this, col_list)
        return out

    def resolve(self, col: exp.Column, sel: exp.Select, aggs: set, depth=0) -> list[str]:
        if depth > 25:
            return []
        srcs = self.sources(sel)
        q = (col.table or "").lower()
        if not q and col.name.lower() in self.pseudo_columns:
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
    depth, cut = 0, None
    code, _ = code_only(sql)
    for m in re.finditer(r"[()]|\bfrom\b", code, re.I):
        tok = m.group(0)
        if tok == "(":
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
    for t in TABLE_REF_RE.findall(code_only(sql, blank_quotes=False)[0]):
        full = ".".join(p.strip().strip('"') for p in t.split("."))
        full = ".".join(full.split(".")[-2:])
        if full.lower() not in seen:
            seen.add(full.lower())
            tables.append({"tab": tab, "report_name": report, "table": full, "alias": ""})
    return cols, tables


def analyse_report(tab, report, raw, dialect, fallbacks, from_spreadsheet: bool = False):
    status, sql, notes = prepare_sql(raw, from_spreadsheet)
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
    an = Analyzer(tree, dialect)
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
