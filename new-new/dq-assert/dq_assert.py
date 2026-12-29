#!/usr/bin/env python3
"""dq_assert.py - data quality checks declared in JSON, compiled to plain read-only SQL.

Answers "does this data meet the rules we agreed, and which rows break them?". Every check compiles to
one SELECT that returns the failing rows, plus a COUNT over it. Nothing else is ever sent to the
database, so a reviewer can read exactly what will run. Where nothing at all may be executed by a
tool, `compile` writes the .sql files and a DBA runs them.

Check types: row_count (min/max), not_null, unique (single or composite key), accepted_values,
referential, range, regex, freshness (max age of a timestamp column vs now), custom_sql (must
return zero rows). Per check: severity error | warn, an optional `where` filter, `sample` limit.

Usage:
    python dq_assert.py compile   --suite suite.json --out <dir> [--dialect D]
    python dq_assert.py run       --suite suite.json --out <dir> (--sqlite <db> | --connect <module>
                                  --connect-env <ENV_VAR>) [--dialect D]
                                  [--classified column_classes.csv | --raw-samples]
    python dq_assert.py bootstrap --columns <catalog>/columns.csv [--constraints constraints.csv]
                                  [--classified column_classes.csv] --out suite.json

Inputs:
    --suite         check suite JSON (copy dq-assert.example.json)
    --dialect       sqlite (built in) | postgres | snowflake | databricks | redshift - read from
                    <dialect>/dialect.json beside this script; overrides the suite's "dialect"
    --sqlite        reference DB-API adapter (standard library)
    --connect       any DB-API 2.0 driver module, imported lazily (e.g. pg8000.dbapi);
                    --connect-env names an env var holding the connect() keyword arguments as JSON.
                    The value is never printed.
    --columns       catalog-harvest columns.csv; --constraints the optional key list
                    (table_schema, table_name, constraint_type, column_name, ref_table_schema,
                    ref_table_name, ref_column_name); --classified column-classify's
                    column_classes.csv, read with its `load_classes`: a classified column's checks
                    become error severity and gain a format check. Classes only steer severity here
                    (no action, no destination), so no policy is needed.
    run --classified  the same file: in failing sample rows, each value of a classified column is
                    replaced by a short sha256 tag (columns matched case-insensitively).
    run --raw-samples write the sample rows as read. With neither flag, results.json keeps only
                    the failing count and the sample's column names.

Outputs (compile): <out>/<nn>_<check>.sql and <out>/manifest.json
Outputs (run):     <out>/results.json, <out>/junit.xml, <out>/results.md
Outputs (bootstrap): a starter suite JSON

Exit codes: 0 clean, 1 an error-severity check failed (or could not run), 2 bad suite / input.
Every statement passes a read-only check before it runs: the sql-and-write-gates module when
sqlglot is available, otherwise the built-in one (single SELECT/WITH, no DML/DDL keywords).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402
try:
    sys.path.insert(0, str(resolve("sql-text", start=HERE)))
    from sql_text import strip  # noqa: E402
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"dq-assert: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)


_CLASSIFY = {}


def column_classify():
    """column-classify's exported module, loaded on first use: only --classified (bootstrap and run) reads it.
    A missing module (LookupError) is bad input, so exit 2."""
    if "mod" not in _CLASSIFY:
        try:     # column_classify resolves its own dependencies as it loads: a LookupError there too
            path = resolve("column-classify", "column_classify", start=HERE)
            spec = importlib.util.spec_from_file_location("column_classify", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except LookupError as e:
            raise SystemExit(f"required module missing: {e}")
        _CLASSIFY["mod"] = mod
    return _CLASSIFY["mod"]


def guardrail_path():
    """sql_guardrail.py of the sql-and-write-gates module, or None (the built-in check then runs)."""
    return resolve("sql-and-write-gates", "sql_guardrail", start=HERE, optional=True,
                   fallback="using the built-in read-only check")

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
TYPES = ("row_count", "not_null", "unique", "accepted_values", "referential", "range", "regex",
         "freshness", "custom_sql")
SQLITE = {
    "quote": "\"",
    "regex_fail": "NOT ({col} REGEXP {pat})",
    "now_minus_hours": "datetime('now', '-{hours} hours')",
    "ts_cast": "datetime({col})",
    "limit": "{sql} LIMIT {n}",
    "sqlglot": "sqlite",
}


# --- read-only check (copied into each module that runs SQL) -------------------------------------
DML_DDL = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|COPY|CALL|EXEC|"
                     r"EXECUTE|ATTACH|DETACH|PRAGMA|VACUUM|INTO|SET|USE|LOCK|COMMIT|ROLLBACK|BEGIN|UNLOAD|"
                     r"PUT|REMOVE|OPTIMIZE|REFRESH|ANALYZE)\b", re.IGNORECASE)


def builtin_readonly(sql: str) -> None:
    body = strip.blank_literals(sql).strip().rstrip(";").strip()
    if not body:
        raise ValueError("empty statement")
    if ";" in body:
        raise ValueError("more than one statement")
    if not re.match(r"^\(*\s*(SELECT|WITH)\b", body, re.IGNORECASE):
        raise ValueError("statement must start with SELECT or WITH")
    hit = DML_DDL.search(body)
    if hit:
        raise ValueError(f"non-read keyword {hit.group(1).upper()}")


_GUARD = {"loaded": False, "mod": None}


def _guardrail():
    if not _GUARD["loaded"]:
        _GUARD["loaded"] = True
        try:
            path = guardrail_path()
            if path is None:
                return None
            spec = importlib.util.spec_from_file_location("sql_guardrail", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("sql_guardrail", mod)   # its dataclasses look themselves up here
            spec.loader.exec_module(mod)
            _GUARD["mod"] = mod if getattr(mod, "sqlglot", None) is not None else None
        except Exception:   # missing file or unloadable: the built-in check still runs
            _GUARD["mod"] = None
    return _GUARD["mod"]


def readonly_check(sql: str, dialect: str = "") -> str:
    """Raise ValueError unless sql is one read-only statement. Returns which checker judged it."""
    builtin_readonly(sql)               # always: cheap and dependency-free
    g = _guardrail()
    if g is None:
        return "builtin"
    try:
        trees = [t for t in g.sqlglot.parse(sql, read=dialect or None) if t is not None]
    except Exception:
        return "builtin (sqlglot could not parse this dialect)"
    if len(trees) != 1 or not isinstance(trees[0], (g.exp.Select, g.exp.SetOperation)):
        raise ValueError("guardrail: not a single SELECT")
    if any(True for _ in trees[0].find_all(*g._forbidden())):
        raise ValueError("guardrail: contains a non-read operation")
    return "sql_guardrail"


# --- DB-API connection (copied) -------------------------------------------------------------------
def connect(sqlite_path=None, module=None, env_var=None):
    if sqlite_path:
        conn = sqlite3.connect(str(sqlite_path))
        conn.create_function("REGEXP", 2, lambda p, v: v is not None and re.search(p, str(v)) is not None)
        return conn
    if not module:
        raise SystemExit("run needs --sqlite <db> or --connect <dbapi module>")
    try:
        drv = importlib.import_module(module)
    except ImportError as e:
        raise SystemExit(f"driver {module} is not installed ({e}). Use compile mode instead.")
    kwargs = {}
    if env_var:
        raw = os.environ.get(env_var)
        if raw is None:
            raise SystemExit(f"env var {env_var} is not set")
        try:
            kwargs = json.loads(raw)
        except ValueError:
            raise SystemExit(f"env var {env_var} must hold JSON connect() arguments")
    return drv.connect(**kwargs)


# --- compiling ------------------------------------------------------------------------------------
def load_dialect(name: str) -> dict:
    if name in ("", "sqlite"):
        return dict(SQLITE)
    path = HERE / name / "dialect.json"
    if not path.is_file():
        raise SystemExit(f"unknown dialect {name}: {path} not found")
    d = dict(SQLITE)
    d.update(json.loads(path.read_text(encoding="utf-8")))
    return d


class Compiler:
    def __init__(self, dialect: dict):
        self.d = dialect

    def ident(self, name: str) -> str:
        parts = str(name).split(".")
        for p in parts:
            if not IDENT.match(p):
                raise SystemExit(f"invalid identifier {name!r}")
        q = self.d["quote"]
        return ".".join(f"{q}{p}{q}" for p in parts)

    @staticmethod
    def lit(v) -> str:
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, (int, float)):
            return repr(v)
        return "'" + str(v).replace("'", "''") + "'"

    def where(self, chk: dict, *extra) -> str:
        parts = [f"({chk['where']})"] if chk.get("where") else []
        parts += [f"({e})" for e in extra if e]
        return (" WHERE " + " AND ".join(parts)) if parts else ""

    def failing(self, chk: dict) -> str:
        t = chk["type"]
        if t == "custom_sql":
            return chk["sql"].strip().rstrip(";")
        tbl = self.ident(chk["table"])
        cols = chk.get("columns") or ([chk["column"]] if chk.get("column") else [])
        qc = [self.ident(c) for c in cols]
        if t != "row_count" and not qc:
            raise SystemExit(f"check {chk['name']}: needs column / columns")
        c = qc[0] if qc else ""
        if t == "not_null":
            return f"SELECT * FROM {tbl}" + self.where(chk, " OR ".join(f"{x} IS NULL" for x in qc))
        if t == "unique":
            keys = ", ".join(qc)
            nn = " AND ".join(f"{x} IS NOT NULL" for x in qc)
            return f"SELECT {keys}, COUNT(*) AS dup_count FROM {tbl}{self.where(chk, nn)} GROUP BY {keys} HAVING COUNT(*) > 1"
        if t == "accepted_values":
            if not chk.get("values"):
                raise SystemExit(f"check {chk['name']}: accepted_values needs values")
            vals = ", ".join(self.lit(v) for v in chk["values"])
            return f"SELECT * FROM {tbl}" + self.where(chk, f"{c} IS NOT NULL AND {c} NOT IN ({vals})")
        if t == "referential":
            ref, rcol = self.ident(chk["ref_table"]), self.ident(chk["ref_column"])
            return (f"SELECT c.* FROM {tbl} c" + self.where(
                chk, f"c.{c} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {ref} r WHERE r.{rcol} = c.{c})"))
        if t == "range":
            conds = []
            if chk.get("min") is not None:
                conds.append(f"{c} < {self.lit(chk['min'])}")
            if chk.get("max") is not None:
                conds.append(f"{c} > {self.lit(chk['max'])}")
            if not conds:
                raise SystemExit(f"check {chk['name']}: range needs min and/or max")
            return f"SELECT * FROM {tbl}" + self.where(chk, " OR ".join(conds))
        if t == "regex":
            pat = self.d["regex_fail"].format(col=c, pat=self.lit(chk["pattern"]))
            return f"SELECT * FROM {tbl}" + self.where(chk, f"{c} IS NOT NULL AND {pat}")
        if t == "row_count":
            conds = []
            if chk.get("min") is not None:
                conds.append(f"row_count < {int(chk['min'])}")
            if chk.get("max") is not None:
                conds.append(f"row_count > {int(chk['max'])}")
            if not conds:
                raise SystemExit(f"check {chk['name']}: row_count needs min and/or max")
            return (f"SELECT row_count FROM (SELECT COUNT(*) AS row_count FROM {tbl}{self.where(chk)}) q"
                    f" WHERE {' OR '.join(conds)}")
        if t == "freshness":
            hours = float(chk["max_age_hours"])
            hours = int(hours) if hours.is_integer() else hours
            limit = self.d["now_minus_hours"].format(hours=hours)
            latest = self.d["ts_cast"].format(col="latest")
            return (f"SELECT latest FROM (SELECT MAX({c}) AS latest FROM {tbl}{self.where(chk)}) q"
                    f" WHERE latest IS NULL OR {latest} < {limit}")
        raise SystemExit(f"check {chk.get('name')}: unknown type {t}")

    def count(self, failing: str) -> str:
        return f"SELECT COUNT(*) AS failing FROM ({failing}) f"

    def sample(self, failing: str, n: int) -> str:
        return self.d["limit"].format(sql=failing, n=int(n))


def load_suite(path: Path) -> dict:
    try:
        suite = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"suite {path} could not be read ({e})")
    checks = suite.get("checks")
    if not isinstance(checks, list) or not checks:
        raise SystemExit("suite needs a non-empty \"checks\" list")
    defaults = suite.get("defaults") or {}
    seen = set()
    for i, chk in enumerate(checks):
        for k, v in defaults.items():
            chk.setdefault(k, v)
        chk.setdefault("severity", "error")
        chk.setdefault("sample", 20)
        if chk.get("type") not in TYPES:
            raise SystemExit(f"check #{i + 1}: type must be one of {', '.join(TYPES)}")
        if chk["severity"] not in ("error", "warn"):
            raise SystemExit(f"check #{i + 1}: severity must be error or warn")
        if chk["type"] != "custom_sql" and not chk.get("table"):
            raise SystemExit(f"check #{i + 1}: needs a table")
        if chk["type"] == "custom_sql" and not chk.get("sql"):
            raise SystemExit(f"check #{i + 1}: custom_sql needs sql")
        chk.setdefault("name", f"{chk['type']}_{chk.get('table', 'custom')}_{'_'.join(chk.get('columns') or [chk.get('column', '')])}".strip("_"))
        chk["name"] = re.sub(r"[^A-Za-z0-9_]+", "_", chk["name"])
        if chk["name"] in seen:
            raise SystemExit(f"duplicate check name {chk['name']}")
        seen.add(chk["name"])
    return suite


def compile_suite(suite: dict, dialect: dict) -> list:
    comp = Compiler(dialect)
    out = []
    for chk in suite["checks"]:
        failing = comp.failing(chk)
        sql = {"failing": failing, "count": comp.count(failing), "sample": comp.sample(failing, chk["sample"])}
        for s in sql.values():
            try:
                readonly_check(s, dialect.get("sqlglot", ""))
            except ValueError as e:
                raise SystemExit(f"check {chk['name']}: refused by the read-only check ({e})")
        out.append({"check": chk, "sql": sql})
    return out


def write_compiled(compiled: list, out: Path, dialect_name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    for i, item in enumerate(compiled, 1):
        chk, sql = item["check"], item["sql"]
        name = f"{i:02d}_{chk['name']}.sql"
        (out / name).write_text(
            f"-- check: {chk['name']}  type: {chk['type']}  severity: {chk['severity']}  dialect: {dialect_name}\n"
            f"-- PASS when the count query returns 0.\n\n-- count\n{sql['count']};\n\n"
            f"-- failing rows (sample of {chk['sample']})\n{sql['sample']};\n", encoding="utf-8")
        manifest.append({"file": name, "name": chk["name"], "type": chk["type"], "severity": chk["severity"]})
    (out / "manifest.json").write_text(json.dumps({"dialect": dialect_name, "checks": manifest}, indent=2), encoding="utf-8")


def tag(value) -> str:
    """A classified value in a sample: a short sha256, so equal values still look equal."""
    return "sha256:" + hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


_NAME_PART = re.compile(r'"[^"]*"|\[[^\]]*\]|`[^`]*`|[^."\[`]+')


def _name_parts(name) -> list:
    """The parts of a dotted object name with a quoted part kept whole and its quotes dropped, so
    `"sales.eu".orders` and `[sales.eu].orders` are both (sales.eu, orders)."""
    return [p[1:-1] if p[:1] in '"[`' and len(p) > 1 else p for p in _NAME_PART.findall(str(name))]


def _same_object(cc, row_object, obj) -> bool:
    """Whether a classification row names the check's own object. rows_for matches on the last dotted
    part only; clearing a column is stricter. When either name is qualified the full dotted names
    (folded like column-classify folds them) must be equal, so `archive.orders_view` does not clear
    `main.orders_view`. Two bare names compare as the one part they have."""
    full = lambda o: tuple(cc.fold(p) for p in _name_parts(o))  # noqa: E731
    return full(row_object) == full(obj)


def _classified_here_or_unknown(classes, column, obj) -> bool:
    """Whether a sample's column must be tagged. Yes when a row for (column, obj) has classes. Also yes
    when no row names this very object (see _same_object) but the column is classified on some object:
    a view, a copy, or another schema's table is not evidence the column is clean. A row naming this
    object with no classes is the positive "unclassified here", and the value shows."""
    here = classes.rows_for(column, obj)
    if any(r.classes for r in here):
        return True
    if obj is None:
        return False
    cc = column_classify()
    if any(_same_object(cc, r.object, obj) for r in here):
        return False
    return any(r.classes for r in classes.rows_for(column, None))


def run_suite(compiled: list, conn, classes=None, raw_samples=False) -> list:
    """Run each check. A failing check's sample rows are written only as far as the caller allows:
    with `classes` (column-classify's Classifications) every column that a row classifies is
    replaced by its tag; with `raw_samples` the rows go out as read; with neither, only the
    sample's column names are kept."""
    results = []
    for item in compiled:
        chk, sql = item["check"], item["sql"]
        res = {"name": chk["name"], "type": chk["type"], "severity": chk["severity"],
               "table": chk.get("table", ""), "sql": sql["failing"], "failing_count": None, "sample": []}
        try:
            cur = conn.cursor()
            cur.execute(sql["count"])
            res["failing_count"] = int(cur.fetchone()[0])
            if res["failing_count"]:
                cur.execute(sql["sample"])
                cols = [d[0] for d in cur.description]
                rows = [dict(zip(cols, [v if isinstance(v, (int, float, str, type(None))) else str(v) for v in r]))
                        for r in cur.fetchall()]
                if classes is not None:
                    obj = chk.get("table") or None
                    hidden = {c for c in cols if _classified_here_or_unknown(classes, c, obj)}
                    res["sample"] = [{c: (tag(v) if c in hidden and v is not None else v) for c, v in row.items()}
                                     for row in rows]
                    res["sample_values"] = "classified columns tagged"
                elif raw_samples:
                    res["sample"] = rows
                else:
                    res["sample_columns"] = cols
                    res["sample_values"] = "withheld"
            res["status"] = "pass" if res["failing_count"] == 0 else "fail"
        except Exception as e:  # a check that cannot run is reported, not hidden
            res["status"] = "error"
            res["error"] = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
        results.append(res)
    return results


def write_results(results: list, out: Path, suite_name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (out / "results.json").write_text(json.dumps({"suite": suite_name, "run_at": stamp, "results": results},
                                                 indent=2, default=str), encoding="utf-8")
    fails = [r for r in results if r["status"] != "pass"]
    x = [f'<?xml version="1.0" encoding="UTF-8"?>',
         f'<testsuite name="{xml_escape(suite_name)}" tests="{len(results)}" failures="{len(fails)}" timestamp="{stamp}">']
    for r in results:
        x.append(f'  <testcase classname="dq.{xml_escape(r["table"] or "custom")}" name="{xml_escape(r["name"])}">')
        if r["status"] == "fail":
            x.append(f'    <failure message="{r["failing_count"]} failing rows (severity {r["severity"]})">'
                     f'{xml_escape(r["sql"])}</failure>')
        elif r["status"] == "error":
            x.append(f'    <error message="{xml_escape(r.get("error", ""), {chr(34): "&quot;"})}"/>')
        x.append("  </testcase>")
    x.append("</testsuite>")
    (out / "junit.xml").write_text("\n".join(x) + "\n", encoding="utf-8")
    md = [f"# Data quality: {suite_name}", "", f"Run at {stamp}. {len(results) - len(fails)}/{len(results)} passed.", "",
          "| status | severity | check | type | failing |", "|---|---|---|---|---|"]
    for r in results:
        md.append(f"| {r['status'].upper()} | {r['severity']} | {r['name']} | {r['type']} | "
                  f"{r['failing_count'] if r['failing_count'] is not None else r.get('error', '')} |")
    (out / "results.md").write_text("\n".join(md) + "\n", encoding="utf-8")


# --- bootstrap ------------------------------------------------------------------------------------
FORMAT_RULES = [{"column_pattern": r"e_?mail", "pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"}]


def read_rows(path: Path) -> list:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]


def bootstrap(columns: Path, constraints=None, classified=None) -> dict:
    cols = read_rows(columns)
    if not cols or "column_name" not in cols[0]:
        raise SystemExit(f"{columns} is not a catalog-harvest columns.csv")
    tname = lambda r, s="table_schema", t="table_name": f"{r[s]}.{r[t]}".lower()  # noqa: E731
    checks, pk = [], {}
    if constraints:
        for r in read_rows(constraints):
            ct = r.get("constraint_type", "").upper()
            if ct in ("PRIMARY KEY", "UNIQUE"):
                pk.setdefault((tname(r), ct), []).append(r["column_name"].lower())
            elif ct == "FOREIGN KEY":
                checks.append({"name": f"fk_{r['table_name']}_{r['column_name']}", "type": "referential",
                               "table": tname(r), "column": r["column_name"].lower(),
                               "ref_table": tname(r, "ref_table_schema", "ref_table_name"),
                               "ref_column": r["ref_column_name"].lower(), "severity": "error"})
    else:   # no constraint export: a first NOT NULL *_id / id column is a candidate key, warn only
        first = {}
        for r in cols:
            if r.get("ordinal_position") == "1":
                first[tname(r)] = r
        for t, r in first.items():
            name = r["column_name"].lower()
            if (name == "id" or name.endswith("_id")) and r.get("is_nullable", "").upper() == "NO":
                pk[(t, "CANDIDATE")] = [name]
    for (t, kind), keycols in sorted(pk.items()):
        sev = "warn" if kind == "CANDIDATE" else "error"
        short = t.split(".")[-1]
        checks.insert(0, {"name": f"pk_unique_{short}", "type": "unique", "table": t, "columns": keycols, "severity": sev})
        checks.insert(0, {"name": f"pk_not_null_{short}", "type": "not_null", "table": t, "columns": keycols, "severity": sev})
    covered = {(c["table"], col) for c in checks if c["type"] == "not_null" for col in c["columns"]}
    for r in cols:
        t, c = tname(r), r["column_name"].lower()
        if r.get("is_nullable", "").upper() == "NO" and (t, c) not in covered:
            checks.append({"name": f"not_null_{t.split('.')[-1]}_{c}", "type": "not_null", "table": t,
                           "columns": [c], "severity": "warn"})
    if classified:
        cc = column_classify()
        try:
            rows = cc.load_classes(classified).rows
        except cc.ClassifyError as e:
            raise SystemExit(str(e))
        found = {}      # objects are matched by their last part, so the classes of all of them are unioned
        for r in rows:
            if r.classes:
                found.setdefault((r.object.lower().split(".")[-1], r.column.lower()), set()).update(r.classes)
        tagged = {k: ";".join(sorted(v)) for k, v in found.items()}
        for chk in checks:
            for c in chk.get("columns") or [chk.get("column")]:
                if (chk["table"].split(".")[-1], c) in tagged:
                    chk["severity"] = "error"
                    chk["note"] = f"classified: {tagged[(chk['table'].split('.')[-1], c)]}"
        for r in cols:
            t, c = tname(r), r["column_name"].lower()
            cls = tagged.get((t.split(".")[-1], c))
            if not cls:
                continue
            for rule in FORMAT_RULES:
                if re.search(rule["column_pattern"], c):
                    checks.append({"name": f"format_{t.split('.')[-1]}_{c}", "type": "regex", "table": t, "column": c,
                                   "pattern": rule["pattern"], "severity": "error", "note": f"classified: {cls}"})
    return {"name": f"bootstrap_{columns.parent.name}", "dialect": "sqlite",
            "defaults": {"sample": 20}, "checks": checks}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("compile", "run"):
        p = sub.add_parser(name)
        p.add_argument("--suite", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--dialect")
        if name == "run":
            p.add_argument("--sqlite", type=Path)
            p.add_argument("--connect")
            p.add_argument("--connect-env")
            g = p.add_mutually_exclusive_group()
            g.add_argument("--classified", type=Path,
                           help="column-classify's column_classes.csv: classified values in samples are tagged")
            g.add_argument("--raw-samples", action="store_true",
                           help="write failing sample rows as read (default without --classified: column names only)")
    p = sub.add_parser("bootstrap")
    p.add_argument("--columns", type=Path, required=True)
    p.add_argument("--constraints", type=Path)
    p.add_argument("--classified", type=Path)
    p.add_argument("--out", type=Path, required=True)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "bootstrap":
            suite = bootstrap(a.columns, a.constraints, a.classified)
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(json.dumps(suite, indent=2) + "\n", encoding="utf-8")
            print(f"wrote {len(suite['checks'])} checks to {a.out}; review severities, then compile or run")
            return 0
        suite = load_suite(a.suite)
        dname = a.dialect or suite.get("dialect", "sqlite")
        compiled = compile_suite(suite, load_dialect(dname))
        if a.cmd == "compile":
            write_compiled(compiled, a.out, dname)
            print(f"compiled {len(compiled)} checks to {a.out} ({dname}); each count query must return 0")
            return 0
        if a.sqlite and not a.sqlite.is_file():
            raise SystemExit(f"sqlite database {a.sqlite} not found")
        classes = None
        if a.classified:
            cc = column_classify()
            try:
                classes = cc.load_classes(a.classified)
                for r in classes.rows:              # a case-only clash is refused now, not mid-run
                    classes.rows_for(r.column, r.object)
            except cc.ClassifyError as e:
                raise SystemExit(str(e))
        conn = connect(a.sqlite, a.connect, a.connect_env)
    except SystemExit as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    try:
        results = run_suite(compiled, conn, classes, a.raw_samples)
    finally:
        conn.close()
    write_results(results, a.out, suite.get("name", a.suite.stem))
    bad = 0
    for r in results:
        flag = r["status"] != "pass"
        print(f"{r['status'].upper():5s} {r['severity']:5s} {r['name']}"
              + (f"  ({r['failing_count']} failing)" if r["status"] == "fail" else "")
              + (f"  ({r.get('error')})" if r["status"] == "error" else ""))
        bad += flag and r["severity"] == "error"
    print(f"RESULT: {bad} error-severity failure(s); details in {a.out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
