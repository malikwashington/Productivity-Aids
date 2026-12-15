"""Profile report SQL as markdown: one document per report, plus an index.

Answers "how is this report built?": header (status, source tables, grain), the join chain, tables used with
each column's role, output columns with business names, filters, a Mermaid ER diagram, automatic findings
(each with a question for the report owner) and a draft target-function skeleton. Generation is deterministic,
so re-run it any time; a hand-written analyst-notes block in each profile survives every re-run.

Usage:
    python profile_reports.py --sql-dir <folder of .sql files> --out-dir <folder> [options]

Inputs:
    --sql-dir        one .sql file per report. "NNN_<name>.sql" gives report id <PREFIX>-NNN and name <name>;
                     other files are numbered in sorted order.
    --dialect        sqlglot read dialect (default: redshift; e.g. postgres, oracle, tsql, databricks)
    --id-prefix      report id prefix (default: RPT)
    --report N       limit to report number N (repeatable); the index and CSV are only rebuilt on full runs
    --target-schema  schema of the draft target function (default: <catalog>.<schema>)
  Optional metadata CSVs (UTF-8, with headers); table = table name with or without schema:
    --names          table,column,business_name   -> business names in output columns and the ER diagram
    --types          table,column,type            -> column types in the ER diagram and the skeleton
    --relationships  left_table,right_table,left_card,right_card,name
                     cards: one..one | zero..one | one..many | zero..many -> ER cardinality

Outputs in --out-dir:
    <ID>_<slug>.md       the profile
    INDEX.md             all reports with SQL status, table / column counts and finding types
    report_profiles.csv  the same as CSV

Safety:
    - A profile without the generator marker counts as hand-written and is never overwritten; the script writes
      <name>.generated.md next to it instead.
    - Notes live between <!-- ANALYST-NOTES:START --> and <!-- ANALYST-NOTES:END -->. If a report is renumbered,
      notes follow it by report name. After writing, the run fails if any non-empty notes block is missing.

Exit code: 0 when every selected report was profiled and written (and, on a full run, INDEX.md and the CSV);
1 when any report failed to profile or to write, or analyst notes went missing.

Requires: python -m pip install sqlglot
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sql_analysis import (  # noqa: E402
    Analyzer, analyse_report, branches, exp, get_from, long_path, parse_sql, prepare_sql, split_and,
    write_text_safely,
)

MARK = "<!-- generated-by: report-profile -->"
NOTES_START, NOTES_END = "<!-- ANALYST-NOTES:START -->", "<!-- ANALYST-NOTES:END -->"
TIME_WORDS = re.compile(r"previous|prior|last|month|monthly|week|ytd|year|quarter|daily|today|current", re.I)
TIME_FILTER = re.compile(r"current_date|getdate|sysdate|now\(|date_trunc|add_months|dateadd|datediff|"
                         r"trunc\(|:\w+|\?|%\(\w+\)s|\$\{?\w+\}?|current_timestamp|extract\s*\(", re.I)
FILE_RE = re.compile(r"^(\d+)[_\- ]+(.+)$")


def read_csv(p: Path | None) -> list[dict]:
    if not p:
        return []
    with long_path(p).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def fslug(s: str, n=45) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:n] or "report"


def ident(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", s) or "X"


def md(s) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def map_type(t: str) -> str:
    t = (t or "").lower()
    if t.startswith(("int", "bigint", "smallint")):
        return "int"
    if t.startswith(("decimal", "numeric", "float", "double", "real")):
        return "decimal"
    if t == "date":
        return "date"
    if t.startswith(("datetime", "timestamp")):
        return "timestamp"
    if t.startswith(("character", "char", "varchar", "string", "text")):
        return "string"
    return "unknown"


def tc_key(table: str, column: str) -> str:
    return f"{table.strip().lower().split('.')[-1]}.{column.strip().lower()}"


# ---------------------------------------------------------------- optional metadata
class Metadata:
    def __init__(self, names: Path | None, types: Path | None, relationships: Path | None):
        self.names = {tc_key(r["table"], r["column"]): r["business_name"] for r in read_csv(names)
                      if r.get("table") and r.get("column") and r.get("business_name")}
        self.col_types = {tc_key(r["table"], r["column"]): r["type"] for r in read_csv(types)
                          if r.get("table") and r.get("column")}
        self.rels = [{"name": r.get("name", ""), "left": {r["left_table"].strip().lower().split(".")[-1]},
                      "right": {r["right_table"].strip().lower().split(".")[-1]},
                      "lcard": r.get("left_card", ""), "rcard": r.get("right_card", "")}
                     for r in read_csv(relationships) if r.get("left_table") and r.get("right_table")]

    def business_name(self, phys: str) -> str:
        return self.names.get(".".join(phys.lower().split(".")[-2:]), "")

    def col_type(self, phys: str) -> str:
        return self.col_types.get(".".join(phys.lower().split(".")[-2:]), "")

    def cardinality(self, a: set, b: set):
        """Mermaid markers (left, right) and relationship name, oriented a -> b."""
        for r in self.rels:
            if a & r["left"] and b & r["right"]:
                lc, rc, name = r["lcard"], r["rcard"], r["name"]
                break
            if b & r["left"] and a & r["right"]:
                lc, rc, name = r["rcard"], r["lcard"], r["name"]
                break
        else:
            return "}o", "o{", ""
        left = {"one..one": "||", "zero..one": "|o", "one..many": "}|", "zero..many": "}o"}.get(lc, "}o")
        right = {"one..one": "||", "zero..one": "o|", "one..many": "|{", "zero..many": "o{"}.get(rc, "o{")
        return left, right, name


# ---------------------------------------------------------------- SQL structure
def analyse_structure(tree):
    """Entities (aliases), join edges, column usage per alias, outer projections."""
    an = Analyzer(tree)
    ents, edges = {}, {}
    # Aliases are scoped per SELECT; short aliases (a, e, t1) are reused for different tables in
    # different subqueries, so each (scope, alias) gets a unique entity key.
    scope_map: dict[int, dict[str, str]] = {}
    sig_key: dict = {}
    selects = list(tree.find_all(exp.Select))
    for sel in selects:
        m = scope_map.setdefault(id(sel), {})
        for alias, (kind, val, _) in an.sources(sel).items():
            if not alias:
                continue
            sig = ("table", val.lower()) if kind == "table" else ("derived", id(val))
            if (alias, sig) in sig_key:
                m[alias] = sig_key[(alias, sig)]
                continue
            key, n = alias, 1
            while key in ents:
                n += 1
                key = f"{alias}_{n}"
            sig_key[(alias, sig)] = key
            m[alias] = key
            ents[key] = {"alias": key, "kind": kind, "physical": val if kind == "table" else "",
                         "union": False, "components": [], "_query": val if kind == "derived" else None}

    def resolve_alias(node, alias):
        """Entity key for an alias as seen from node (innermost enclosing SELECT first)."""
        p = node
        while p is not None:
            if isinstance(p, exp.Select) and alias in scope_map.get(id(p), {}):
                return scope_map[id(p)][alias]
            p = p.parent
        return alias

    for e in ents.values():
        q = e.pop("_query")
        if q is None:
            continue
        bs = branches(q)
        e["union"] = len(bs) > 1
        for b in bs:
            f = get_from(b)
            if f is not None:
                e["components"].append(resolve_alias(b, (f.this.alias_or_name or f.this.name).lower()))

    for sel in selects:
        frm = get_from(sel)
        base = resolve_alias(sel, (frm.this.alias_or_name or "").lower()) if frm is not None else ""
        for j in sel.args.get("joins") or []:
            tgt = resolve_alias(sel, (j.this.alias_or_name or "").lower())
            on = j.args.get("on")
            jt = " ".join(x for x in (j.side or "", j.kind or "") if x).upper() or "INNER"
            preds = split_and(on) if on is not None else []
            this_join, extras = [], []
            for p in preds:
                if isinstance(p, exp.EQ) and isinstance(p.left, exp.Column) and isinstance(p.right, exp.Column):
                    qa, qb = (p.left.table or "").lower(), (p.right.table or "").lower()
                    qa = resolve_alias(sel, qa) if qa else qa
                    qb = resolve_alias(sel, qb) if qb else qb
                    if qa and qb and qa != qb:
                        # orient towards the joined alias: (other side) -> (joined table)
                        a, ca, b, cb = (qa, p.left.name, qb, p.right.name) if qb == tgt else (qb, p.right.name, qa, p.left.name)
                        ed = edges.setdefault((a, b), {"type": jt, "keys": [], "extra": []})
                        ed["keys"].append(f"{ca} = {cb}")
                        this_join.append((a, b))
                        continue
                extras.append(p.sql()[:120])
            if not this_join and tgt:
                this_join.append((base, tgt))
                edges.setdefault((base, tgt), {"type": jt, "keys": [], "extra": []})
                if on is None:
                    extras.append("no ON condition (cross join?)")
            if extras:
                edges[this_join[0]]["extra"] += extras
    usage = defaultdict(lambda: defaultdict(set))   # alias -> column -> roles
    for c in tree.find_all(exp.Column):
        q = (c.table or "").lower()
        if not q:
            continue
        q = resolve_alias(c, q)
        role, null_test = "column", False
        child, p = c, c.parent
        while p is not None:
            if (isinstance(p, exp.Is) and child is p.this and isinstance(p.expression, exp.Null)
                    and not isinstance(p.parent, exp.Not)):
                null_test = True   # col IS NULL: with a LEFT JOIN this is an anti-join, not a row filter
            if isinstance(p, exp.Join):
                role = "join key"
                break
            if isinstance(p, (exp.Where, exp.Having)):
                role = "null filter" if null_test else "filter"
                break
            if isinstance(p, exp.Select):
                role = "output"
                break
            child, p = p, p.parent
        usage[q][c.name].add(role)
    return ents, edges, usage


def core_select(tree):
    """Descend through pure wrapper selects (one derived source, no joins) to the select that does the work."""
    sel = branches(tree)[0] if branches(tree) else None
    an = Analyzer(tree)
    while sel is not None and not sel.args.get("joins") and not sel.args.get("group"):
        srcs = an.sources(sel)
        if len(srcs) != 1:
            break
        kind, val, _ = next(iter(srcs.values()))
        if kind != "derived" or not branches(val):
            break
        sel = branches(val)[0]
    return sel


def in_lists(tree) -> list[tuple]:
    out = []
    for i in tree.find_all(exp.In):
        vals = [e.this for e in i.expressions if isinstance(e, exp.Literal)]
        if len(vals) >= 5:
            out.append((i.this.sql(), tuple(sorted(vals))))
    return out


def fallbacks(dialect: str) -> list:
    return ["postgres", None] if dialect == "redshift" else [None]


# ---------------------------------------------------------------- rendering
def render(rep: dict, k: Metadata, dialect: str, shared_lists: list, target_schema: str) -> tuple[str, dict]:
    rid, name, sql_path, seq = rep["id"], rep["name"], rep["path"], rep["seq"]
    raw = long_path(sql_path).read_text(encoding="utf-8")
    rec, cols, rtables, _, filters = analyse_report("", name, raw, dialect, fallbacks(dialect))
    status = rec["sql_status"]
    tree = None
    if status == "ok":
        _, sql, _ = prepare_sql(raw)
        tree, *_ = parse_sql(sql, dialect, fallbacks(dialect))
    findings = []
    ents, edges, usage = ({}, {}, {})
    unaliased_ord: set[int] = set()
    if tree is not None:
        ents, edges, usage = analyse_structure(tree)
        unaliased_ord = {i for i, p in enumerate(branches(tree)[0].expressions, 1)
                         if not isinstance(p, (exp.Alias, exp.Column))}
    phys_tables = sorted({t["table"] for t in rtables})

    def tables_of(alias):
        e = ents.get(alias, {})
        if e.get("kind") == "table":
            return {e["physical"].split(".")[-1].lower()}
        out = set()
        for comp in e.get("components", []):
            if comp != alias:
                out |= tables_of(comp)
        return out

    # ---- findings
    if status == "truncated":
        findings.append(("Truncated SQL", "The SQL is cut off (spreadsheet 32,767-character cell limit, unclosed "
                         "parenthesis or quote). Only output labels and visible tables are known; joins and filters "
                         "are incomplete.", "Re-export the full SQL from the source tool as a .sql file."))
    if status == "parse_error":
        findings.append(("Unparseable SQL", f"sqlglot could not parse it as {dialect}: {rec['parse_error'][:200]}",
                         "Check the dialect (--dialect) or fix the SQL."))
    preds = " ".join(f["predicate"] for f in filters)
    if status == "ok" and TIME_WORDS.search(name) and not TIME_FILTER.search(preds):
        findings.append(("Name implies a time window, SQL has none",
                         f"The name '{name}' suggests a period, but no date / CURRENT_DATE / prompt predicate exists in the SQL.",
                         "Is the period applied in the report layout (detail filter or prompt), or afterwards?"))
    if tree is not None:
        outer = branches(tree)[0]
        unaliased = [str(i) for i, p in enumerate(outer.expressions, 1)
                     if not isinstance(p, (exp.Alias, exp.Column))]
        if unaliased:
            findings.append(("Unaliased computed columns", f"Output column(s) #{', #'.join(unaliased)} have no alias, so their report label is unknown.",
                             "What labels does the report show for them?"))
        consts = [str(i) for i, p in enumerate(outer.expressions, 1) if not list(p.find_all(exp.Column))]
        if consts:
            findings.append(("Constant / system-date columns", f"Column(s) #{', #'.join(consts)} use no table column (e.g. CURRENT_DATE).",
                             "Are they used, or left over from a template?"))
        params = sorted({p.sql() for p in tree.find_all(exp.Placeholder, exp.Parameter)})
        if params:
            findings.append(("Prompts / parameters", f"Runtime parameters: {', '.join(params)}.",
                             "Map each prompt to a typed function parameter."))
        for (a, b), ed in edges.items():
            if ed["type"].startswith("LEFT"):
                used = [c for c, roles in usage.get(b, {}).items() if "filter" in roles]
                if used:
                    findings.append(("LEFT JOIN may act as INNER", f"`{b}` is LEFT-joined but filtered in WHERE on {', '.join(used)}.",
                                     "Is excluding non-matching rows intended?"))
        for alias, e in ents.items():
            roles = set().union(*usage.get(alias, {}).values()) if usage.get(alias) else set()
            joined_inner = any(b == alias and ed["type"] == "INNER" for (a, b), ed in edges.items())
            if roles and roles <= {"join key"} and joined_inner:
                findings.append(("Join-only table (acts as a filter)",
                                 f"`{alias}` contributes no output or filter columns but is INNER-joined, so it drops rows without a match"
                                 + (" and, being a UNION ALL, can duplicate rows." if e["union"] else "."),
                                 "Is the existence check intended?"))
        if outer.args.get("distinct"):
            findings.append(("SELECT DISTINCT", "The outer query de-duplicates rows.", "Is duplication expected upstream (join fan-out)?"))
        for col, vals in in_lists(tree):
            mine = set(vals)
            same = sorted({r for r, v in shared_lists if r != rid and set(v) == mine})
            similar = sorted({r for r, v in shared_lists if r != rid and set(v) != mine
                              and len(mine & set(v)) >= 0.8 * len(mine)})
            msg = f"`{col}` IN ({len(vals)} literal values)"
            if same or similar:
                findings.append(("Hard-coded value list shared with other reports",
                                 msg + (f"; identical list in {', '.join(same)}" if same else "")
                                 + (f"; ≥80% overlapping list in {', '.join(similar)}" if similar else "") + ".",
                                 "Promote it to a governed reference table so copies cannot drift."))
            else:
                findings.append(("Hard-coded value list", msg + ".", "Should it be a governed reference table?"))
    unresolved = [c["report_label"] for c in cols if c["unresolved"] is True]
    if unresolved:
        findings.append(("Unresolved columns", f"Lineage could not be traced for: {', '.join(unresolved[:15])}.",
                         "Check the SQL by hand."))

    # ---- grain
    grain = "unknown (SQL not parsed)"
    if tree is not None:
        core = core_select(tree)
        gb = core.args.get("group") if core is not None else None
        aggs = sorted({c["aggregations"] for c in cols if c["aggregations"]})
        if gb is not None:
            grain = "aggregated, one row per GROUP BY combination: " + ", ".join(e.sql() for e in gb.expressions)[:300]
        elif aggs:
            grain = "aggregated (aggregate functions without GROUP BY)"
        else:
            facts = [e["physical"] for e in ents.values() if e["kind"] == "table" and e["physical"].split(".")[-1].startswith("fact")]
            grain = f"detail list, one row per row of `{facts[-1]}`" if facts else "detail list (no aggregation)"

    # ---- sections
    L = [MARK, f"# Report profile: {name}", "",
         "| | |", "|---|---|",
         f"| **Report ID** | {rid} |",
         f"| **SQL** | `{sql_path.name}` ({len(raw.splitlines())} lines; status **{status}**) |",
         f"| **Source tables** | {len(phys_tables)}: {', '.join(f'`{t}`' for t in phys_tables) or 'n/a'} |",
         f"| **Grain** | {grain} |",
         f"| **Output columns** | {len(cols)}{' (partial)' if status != 'ok' else ''} |",
         f"| **Findings** | {len(findings)} |", ""]
    if rec["status_note"]:
        L += [f"> Extraction note: {md(rec['status_note'])}", ""]

    if edges:
        L += ["## How it is built (join chain)", "", "| From | Join | To | Keys / condition |", "|---|---|---|---|"]
        for (a, b), ed in edges.items():
            keys = " AND ".join(ed["keys"]) or "; ".join(ed["extra"])
            L.append(f"| `{a}` | {ed['type']} | `{b}` | {md(keys)} |")
        derived = [e for e in ents.values() if e["kind"] == "derived"]
        if derived:
            L += ["", "Derived tables:"]
            for e in derived:
                L.append(f"- `{e['alias']}`: {'UNION ALL of' if e['union'] else 'wraps'} "
                         + ", ".join(f"`{c}`" for c in e["components"]))
        L.append("")

    L += ["## Tables used", "", "| Alias | Kind | Physical table | Columns used (role) |", "|---|---|---|---|"]
    if ents:
        for alias, e in ents.items():
            u = usage.get(alias, {})
            used = ", ".join(f"{c} ({'/'.join(sorted(r))})" for c, r in sorted(u.items()))[:600]
            L.append(f"| `{alias}` | {'derived' + (' (UNION)' if e['union'] else '') if e['kind'] == 'derived' else 'table'} | "
                     f"{('`' + e['physical'] + '`') if e['physical'] else ', '.join(f'`{c}`' for c in e['components'])} | {md(used) or 'n/a'} |")
    else:
        for t in phys_tables:
            L.append(f"| n/a | table | `{t}` | n/a (SQL incomplete) |")
    L.append("")

    L += ["## Output columns", "", "| # | Report label | Business name | Source column(s) | Logic | Agg |", "|---|---|---|---|---|---|"]
    for c in cols:
        srcs = [s for s in c["source_columns"].split("; ") if s]
        bn = "; ".join(dict.fromkeys(filter(None, (k.business_name(s) for s in srcs if not s.startswith(("?", "(")))))) or ""
        logic = "direct" if c["is_passthrough"] is True else f"`{md(c['expression'][:160])}`"
        label = "*(no alias)*" if int(c["ordinal"]) in unaliased_ord or not c["report_label"] else md(c["report_label"])
        L.append(f"| {c['ordinal']} | {label} | {md(bn)} | {md('; '.join(srcs))[:300]} | {logic} | {c['aggregations']} |")
    L.append("")

    if filters:
        L += ["## Filters", "", "| Scope | Clause | Predicate |", "|---|---|---|"]
        for f in filters:
            p = f["predicate"]
            p = (p[:220] + " …") if len(p) > 220 else p
            L.append(f"| {f['scope']} | {f['clause']} | `{md(p)}` |")
        long_preds = [f for f in filters if len(f["predicate"]) > 220]
        if long_preds:
            L += ["", "<details><summary>Full text of long predicates</summary>", ""]
            for f in long_preds:
                L += ["```sql", f["predicate"], "```"]
            L += ["</details>"]
        L.append("")

    if edges or ents:
        L += ["## ER diagram (high level)", "", "```mermaid", "erDiagram"]
        drawn = set()
        for (a, b), ed in edges.items():
            lm, rm, _ = k.cardinality(tables_of(a), tables_of(b))
            label = (" AND ".join(ed["keys"]) or ed["type"].lower())[:70].replace('"', "'")
            L.append(f'    {ident(a).upper()} {lm}--{rm} {ident(b).upper()} : "{label}"')
            drawn |= {a, b}
        for e in ents.values():
            if e["kind"] == "derived":
                for i, comp in enumerate(e["components"], 1):
                    if comp and comp != e["alias"]:
                        lbl = f"UNION ALL branch {i}" if e["union"] else "derived from"
                        L.append(f'    {ident(comp).upper()} ||--o| {ident(e["alias"]).upper()} : "{lbl}"')
                        drawn |= {comp, e["alias"]}
        for alias in sorted(drawn or ents):
            e = ents.get(alias, {"kind": "table", "physical": alias})
            u = usage.get(alias, {})
            L.append(f"    {ident(alias).upper()} {{")
            if e.get("physical") and e["physical"].split(".")[-1].lower() != alias:
                L.append(f'        string _table "{e["physical"]}"')
            for cname, roles in sorted(u.items(), key=lambda kv: ("join key" not in kv[1], kv[0]))[:14]:
                phys = f"{e.get('physical', '').split('.')[-1]}.{cname}".lower()
                typ = map_type(k.col_type(phys))
                bn = k.business_name(phys).replace('"', "'")
                note = "/".join(sorted(roles)) + (f": {bn}" if bn else "")
                L.append(f'        {typ} {ident(cname)} "{note[:60]}"')
            if not u:
                L.append(f'        string _kind "{"derived" if e.get("kind") == "derived" else "table"}"')
            L.append("    }")
        L += ["```", "*Cardinality comes from --relationships; `}o--o{` means no relationship was found.*", ""]

    L += ["## Automatic findings", ""]
    if findings:
        L += ["| # | Finding | Detail | Question / action |", "|---|---|---|---|"]
        for i, (t, d, q) in enumerate(findings, 1):
            L.append(f"| A{i} | {t} | {md(d)} | {md(q)} |")
    else:
        L.append("None.")
    L.append("")

    if cols and status == "ok":
        fn = fslug(name, 50)
        ret = []
        for c in cols:
            srcs = [s for s in c["source_columns"].split("; ") if s and not s.startswith(("?", "("))]
            bn = k.business_name(srcs[0]) if srcs else ""
            label = "" if int(c["ordinal"]) in unaliased_ord else c["report_label"]
            cname = fslug(bn or label or f"col_{c['ordinal']}", 40)
            typ = map_type(k.col_type(srcs[0])) if srcs and c["is_passthrough"] is True else "string"
            typ = {"string": "STRING", "int": "BIGINT", "decimal": "DECIMAL(38,6)", "date": "DATE", "timestamp": "TIMESTAMP", "unknown": "STRING"}[typ]
            ret.append(f"{cname} {typ}")
        L += ["## Target skeleton (draft SQL table function)", "", "```sql",
              f"CREATE OR REPLACE FUNCTION {target_schema}.{fn}( /* typed parameters from report prompts */ )",
              "RETURNS TABLE (", "  " + ",\n  ".join(ret), ")",
              f"COMMENT 'DRAFT | Source report: \"{name.replace(chr(39), '')}\"'",
              "RETURN SELECT /* columns */ FROM <view>  /* + filters above */;", "```", ""]

    summary = {"report_id": rid, "report_seq": seq, "report_name": name, "sql_status": status,
               "n_tables": len(phys_tables), "n_output_columns": len(cols), "grain": grain,
               "n_findings": len(findings), "finding_types": "; ".join(sorted({f[0] for f in findings}))}
    return "\n".join(L), summary


EMPTY_NOTES = (f"{NOTES_START}\n## Analyst notes\n\n*Add owner answers, interpretations and decisions here. "
               f"This block survives re-generation.*\n{NOTES_END}")
NOTES_RE = re.compile(re.escape(NOTES_START) + r".*?" + re.escape(NOTES_END), re.S)
TITLE_RE = re.compile(r"^# Report profile: (.*)$", re.M)
PROFILE_NAME_RE = re.compile(r"^[^-]+-\d{3,}_.*\.md$")   # <PREFIX>-<NNN or more digits>_<slug>.md


def has_content(notes: str) -> bool:
    return notes.strip() != EMPTY_NOTES.strip()


def existing_notes(out_dir: Path) -> dict[str, dict]:
    """Analyst-notes blocks of the generated profiles already on disk, by file name (with title and prefix)."""
    found = {}
    for p in sorted(long_path(out_dir).glob("*.md")):
        if p.name.endswith(".generated.md") or not PROFILE_NAME_RE.match(p.name):
            continue
        text = p.read_text(encoding="utf-8")
        m, t = NOTES_RE.search(text), TITLE_RE.search(text)
        if MARK in text and m:
            found[p.name] = {"notes": m.group(0), "title": t.group(1).strip() if t else "",
                             "prefix": p.name.split("-", 1)[0]}
    return found


def merge_notes(path: Path, generated: str, rid: str, by_title: dict | None = None,
                name: str = "") -> tuple[str, str, str]:
    """Keep the analyst-notes block from the existing file, else from a profile with the same report name
    and prefix (the report was renumbered). Returns (text, target, notes source file)."""
    notes, source = EMPTY_NOTES, ""
    p = long_path(path)
    if p.exists():
        old = p.read_text(encoding="utf-8")
        if MARK not in old:
            return generated + "\n" + notes + "\n", "generated", ""   # hand-written: caller writes .generated.md
        m = NOTES_RE.search(old)
        if m:
            notes, source = m.group(0), path.name
    if not has_content(notes) and by_title:
        moved = by_title.get((rid.split("-", 1)[0], name.strip()))
        if moved and moved[0] != path.name:
            source, notes = moved
    return generated + "\n" + notes + "\n", "main", source


def discover(sql_dir: Path, prefix: str) -> list[dict]:
    reports = []
    for i, p in enumerate(sorted(long_path(sql_dir).glob("*.sql")), 1):
        m = FILE_RE.match(p.stem)
        seq, name = (int(m.group(1)), m.group(2)) if m else (i, p.stem)
        reports.append({"id": f"{prefix}-{seq:03d}", "seq": seq, "name": name.replace("_", " ").strip(), "path": p})
    return reports


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sql-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--dialect", default="redshift")
    ap.add_argument("--id-prefix", default="RPT")
    ap.add_argument("--report", type=int, action="append", help="limit to these report numbers")
    ap.add_argument("--target-schema", default="<catalog>.<schema>")
    ap.add_argument("--names", type=Path)
    ap.add_argument("--types", type=Path)
    ap.add_argument("--relationships", type=Path)
    a = ap.parse_args(argv)
    k = Metadata(a.names, a.types, a.relationships)
    reports = discover(a.sql_dir, a.id_prefix)
    if not reports:
        sys.exit(f"[ERROR] no .sql files in {a.sql_dir}")
    long_path(a.out_dir).mkdir(parents=True, exist_ok=True)
    before = existing_notes(a.out_dir)
    by_title = {(v["prefix"], v["title"]): (f, v["notes"]) for f, v in before.items() if has_content(v["notes"])}
    selected = [r for r in reports if not a.report or r["seq"] in a.report]

    # value lists shared across reports (needs every parseable report, not just the selection)
    shared: list[tuple[str, tuple]] = []
    for r in reports:
        status, sql, _ = prepare_sql(long_path(r["path"]).read_text(encoding="utf-8"))
        if status != "ok":
            continue
        tree, *_ = parse_sql(sql, a.dialect, fallbacks(a.dialect))
        if tree is not None:
            for _, vals in in_lists(tree):
                shared.append((r["id"], vals))

    summaries, failed, targets = [], [], set()
    for r in selected:
        rid = r["id"]
        fname = f"{rid}_{fslug(r['name'])}.md"
        try:
            text, summ = render(r, k, a.dialect, shared, a.target_schema)
        except Exception as e:  # keep going; report the failure in the index
            print(f"[ERROR] {rid} {r['name']}: {e}", file=sys.stderr)
            summaries.append({"report_id": rid, "report_name": r["name"], "sql_status": "profile_error",
                              "finding_types": str(e)[:200], "file": ""})
            failed.append(f"{rid} (profile error)")
            targets.add(fname)
            continue
        if summ["sql_status"] in ("no_sql", "missing"):
            summ["file"] = ""
            summaries.append(summ)
            continue
        text, target, src = merge_notes(a.out_dir / fname, text, rid, by_title, r["name"])
        if src and src != fname:
            print(f"[WARN] {rid}: analyst notes carried over from {src} (same report name, new number)", file=sys.stderr)
        out_name = fname if target == "main" else fname.replace(".md", ".generated.md")
        if target != "main":
            print(f"[WARN] {fname} is hand-written (no generator marker); wrote {out_name} instead", file=sys.stderr)
        targets.add(out_name)
        if not write_text_safely(a.out_dir / out_name, text):
            print(f"[ERROR] could not write {out_name} (file locked)", file=sys.stderr)
            summ["file"], summ["sql_status"] = "", "write_error"
            failed.append(f"{rid} ({out_name} not written)")
            summaries.append(summ)
            continue
        summ["file"] = out_name
        summaries.append(summ)
        print(f"[OK] {rid} {r['name'][:50]}: {summ['sql_status']}, {summ['n_findings']} findings")

    fields = ["report_id", "report_seq", "report_name", "sql_status", "n_tables", "n_output_columns", "grain",
              "n_findings", "finding_types", "file"]
    if not a.report:   # full run: rebuild the summary CSV and the index
        try:
            with long_path(a.out_dir / "report_profiles.csv").open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                w.writeheader()
                w.writerows(summaries)
        except OSError as e:
            print(f"[ERROR] could not write report_profiles.csv: {e}", file=sys.stderr)
            failed.append("report_profiles.csv not written")
        idx = ["# Report profiles", "",
               "Generated by profile_reports.py. Open a profile for its tables, joins, ER diagram and findings.", "",
               "Status: " + ", ".join(f"{k_}: {v}" for k_, v in Counter(s["sql_status"] for s in summaries).items()), "",
               "| ID | Report | SQL | Tables | Cols | Findings |", "|---|---|---|---|---|---|"]
        for s in summaries:
            link = f"[{md(s['report_name'])}]({s['file']})" if s.get("file") else md(s["report_name"])
            idx.append(f"| {s['report_id']} | {link} | {s['sql_status']} | {s.get('n_tables', '')} | "
                       f"{s.get('n_output_columns', '')} | {md(s.get('finding_types', ''))} |")
        if not write_text_safely(a.out_dir / "INDEX.md", "\n".join(idx) + "\n"):
            print("[ERROR] could not write INDEX.md (file locked)", file=sys.stderr)
            failed.append("INDEX.md not written")
    print(f"Profiled {sum(1 for s in summaries if s.get('file'))} of {len(summaries)} reports -> {a.out_dir}")

    # every analyst-notes block with content must still be on disk, in its own file or the one it moved to
    # Count copies, not distinct texts: two profiles with the same notes must both still have them.
    after = existing_notes(a.out_dir)
    pool = Counter(v["notes"] for v in after.values())
    in_place = {f for f, v in before.items() if f in after and after[f]["notes"] == v["notes"]}
    for f in in_place:
        pool[before[f]["notes"]] -= 1
    lost = []
    for f, v in before.items():
        if not has_content(v["notes"]) or f in in_place:
            continue
        if pool[v["notes"]] > 0:
            pool[v["notes"]] -= 1   # moved with a renumbered report
        else:
            lost.append(f)
    stale = [f for f in before if f not in targets and not a.report]
    n_notes = sum(1 for v in after.values() if has_content(v["notes"]))
    print(f"Analyst notes: {n_notes} profiles with notes, {len(before)} blocks before, {len(after)} after")
    for f in stale:
        print(f"[WARN] {f} was not regenerated (report gone or renamed); left in place, delete it by hand",
              file=sys.stderr)
    errors = []
    if lost:
        errors.append(f"analyst notes missing after the run: {', '.join(lost)}")
    if failed:
        errors.append(f"not profiled or not written: {', '.join(failed)}")
    if errors:
        sys.exit("[ERROR] " + "; ".join(errors))


if __name__ == "__main__":
    main()
