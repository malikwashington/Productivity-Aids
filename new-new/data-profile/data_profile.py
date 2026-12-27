#!/usr/bin/env python3
"""data_profile.py - profile the columns of a CSV file or a database table, and diff two profiles.

Answers "what is actually in this data, before I trust it, map it or build on it?": null %, distinct
count, min / max, length distribution, top values, pattern shapes (`AAA-999`), numeric quantiles,
candidate keys, and candidate foreign keys found by value containment across files. `diff` compares
two profiles of the same data taken at different times (or from two environments) and reports
distribution drift.

Sensitive columns never leave the run as values: for a column named in --sensitive (a plain list,
or a column-classify output CSV read under --policy) the top values and min / max are suppressed,
and in database mode the top-value query is not even issued.

Usage:
    python data_profile.py profile --csv <file> [--csv <file> ...] [options]
    python data_profile.py profile --dbapi sqlite --database <file.db> --table <name> [options]
    python data_profile.py profile --dbapi <driver_module> --dsn-env <ENV_VAR> --table <s.t>
                                   --dialect postgres|snowflake|databricks|redshift|sqlserver
    python data_profile.py compile --dialect <d> --table <s.t> (--columns a,b | --columns-csv <columns.csv>)
                                   [--out-sql profile.sql]
    python data_profile.py diff    --base <old.json> --new <new.json> [--out-json] [--out-md]

Inputs:
    --csv          UTF-8 CSV with a header row (BOM tolerated). Read once, streaming. Repeatable;
                   candidate foreign keys are searched across all files given.
    --dbapi        `sqlite` (built in) or the name of any importable DB-API driver module; it is
                   imported only when used. Connect string comes from the env var named by
                   --dsn-env, never from the command line, and is never printed.
    --dialect      SQL expression templates: built-in sqlite, or sql/<dialect>.json.
    --config       thresholds and caps (copy data-profile.example.json)
    --sensitive    a text file of column names (one per line, `table.column` or `column`), or a
                   column-classify column_classes.csv, read with its `load_classes`: a column is
                   sensitive when its release action under --policy is anything but keep
    --policy       the client policy (data-classes) a column_classes.csv was written under;
                   required with one, and a file classified under another policy is exit 2
    --columns-csv  catalog-harvest columns.csv (table_schema, table_name, column_name, data_type)

Outputs:
    profile        --out-json (default profile.json) and --out-md (default profile.md)
    compile        one .sql file holding every profiling statement, for a DBA to run
    diff           --out-json / --out-md drift report; one line per finding on stdout

Exit codes: 0 clean (profile / compile always, diff without drift), 1 drift found (diff),
2 bad input or config. Needs the column-actions, data-classes and column-classify modules, found by
name through `_kitpath`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import importlib
import importlib.util
import json
import math
import os
import random
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

VERSION = "0.1.0"
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions.actions import ActionError  # noqa: E402
    from data_classes.policy import PolicyError, load_policy, parse_policy  # noqa: E402,F401

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"data-profile: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

# A profile is read by people outside the data's own environment, so classes resolve for release.
DESTINATION = "release"
NUM_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
INT_RE = re.compile(r"^[+-]?\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
BOOL_TOKENS = {"true", "false", "yes", "no", "t", "f", "y", "n"}
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")
LEN_BUCKETS = [(0, 0), (1, 1), (2, 4), (5, 8), (9, 16), (17, 32), (33, 64), (65, 128)]
NUMERIC_TYPES = ("int", "integer", "bigint", "smallint", "tinyint", "numeric", "decimal", "real", "double",
                 "double precision", "float", "number", "money", "long", "short", "byte")

DEFAULTS = {
    "null_tokens": ["", "null", "none", "nan", "n/a"],
    "top_n": 10,
    "distinct_cap": 100000,
    "pattern_cap": 1000,
    "sample_size": 10000,
    "quantiles": [0.01, 0.25, 0.5, 0.75, 0.99],
    "fk_min_containment": 0.95,
    "fk_min_distinct": 2,
    "sensitive": [],
    "drift": {"null_pct_points": 5.0, "distinct_ratio": 0.2, "row_count_ratio": 0.5, "psi": 0.2},
}

SQLITE = {
    "dialect": "sqlite",
    "quote": "\"{}\"",
    "length": "LENGTH(CAST({col} AS TEXT))",
    "profile": ("SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null, COUNT(DISTINCT {col}) AS distinct_count, "
                "MIN({col}) AS min_value, MAX({col}) AS max_value, MIN({len}) AS min_len, MAX({len}) AS max_len, "
                "AVG(CAST({len} AS REAL)) AS avg_len FROM {table}"),
    "top": ("SELECT {col} AS v, COUNT(*) AS n FROM {table} WHERE {col} IS NOT NULL GROUP BY {col} "
            "ORDER BY COUNT(*) DESC, {col} LIMIT {n}"),
    "quantile_expr": None,
    "quantile_query": None,
}


# What a sensitive column may be asked: counts only, no value, length or quantile query.
SENSITIVE_PROFILE = ("SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null, "
                     "COUNT(DISTINCT {col}) AS distinct_count FROM {table}")


class InputError(Exception):
    """Bad input or config: exit 2."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, what: str):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError as e:
        raise InputError(f"{what} {path} could not be read ({e}).")
    except ValueError as e:
        raise InputError(f"{what} {path} is not valid JSON ({e}).")


def load_config(path) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    if path:
        user = load_json(path, "config")
        for k, v in user.items():
            if k == "drift" and isinstance(v, dict):
                cfg["drift"].update(v)
            elif not k.startswith("_"):
                cfg[k] = v
    cfg["null_tokens"] = {str(t).strip().lower() for t in cfg["null_tokens"]}
    return cfg


# ---------------------------------------------------------------------------------------------- sensitive

class Sensitive(list):
    """The (object_or_None, column) rules, lower-cased. `catalogued` is the (object, column) of every
    row of a column_classes.csv when the policy's `unclassified` release rule is not keep: a column
    none of those rows names is then sensitive too. None when there is no such rule."""
    catalogued = None


def _split(name: str):
    n = name.strip().lower()
    if "." in n:
        return tuple(n.rsplit(".", 1))
    return (None, n) if n else None


def classified_names(path, policy_path):
    """`object.column` for each row of a column_classes.csv whose release action is not keep, and
    the names of all its rows when the policy's `unclassified` release rule is not keep (else None).

    Each row resolves for its own object, so one object's override never loosens another's column.
    A class without a release rule resolves to drop and counts; a class the policy lacks is exit 2.
    """
    if not policy_path:
        raise InputError(f"--sensitive {path} is a column_classes.csv: give --policy, the client policy "
                         f"column-classify ran under.")
    policy = load_policy(policy_path)
    classes = column_classify.load_classes(path)
    column_classify.require_policy(classes, policy)
    names = [f"{row.object}.{row.column}" if row.object else row.column for row in classes.rows]
    sensitive = [n for n, row in zip(names, classes.rows)
                 if column_classify.resolve_for(row, policy, DESTINATION).action["action"] != "keep"]
    masks_rest = column_classify.resolve_unclassified(policy, DESTINATION).action["action"] != "keep"
    return sensitive, (names if masks_rest else None)


def load_sensitive(path, extra, policy_path=None) -> Sensitive:
    """Sensitive rules from a name list or a column_classes.csv (which needs `policy_path`)."""
    names, catalogued = list(extra or []), None
    if path:
        p = Path(path)
        if not p.is_file():
            raise InputError(f"--sensitive {path} not found.")
        text = p.read_text(encoding="utf-8-sig")
        first = text.splitlines()[0] if text.strip() else ""
        if "data_classes" in first and "column" in first:
            found, catalogued = classified_names(p, policy_path)
            names += found
        else:
            names += [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    out = Sensitive(r for r in map(_split, names) if r)
    if catalogued is not None:
        out.catalogued = [r for r in map(_split, catalogued) if r]
    return out


def _matches(rules, table: str, column: str) -> bool:
    t, c = table.lower(), column.lower()
    for obj, col in rules:
        if col != c:
            continue
        if obj is None or obj == t or obj.split(".")[-1] == t.split(".")[-1]:
            return True
    return False


def is_sensitive(rules, table: str, column: str) -> bool:
    """Named by a rule, or (with an `unclassified` release rule) named by no row of the classes file."""
    if _matches(rules, table, column):
        return True
    catalogued = getattr(rules, "catalogued", None)
    return catalogued is not None and not _matches(catalogued, table, column)


# ---------------------------------------------------------------------------------------------- csv profile

def shape(v: str) -> str:
    s = "".join("A" if ch.isalpha() else "9" if ch.isdigit() else ch for ch in v)
    return s if len(s) <= 40 else s[:40] + "~"


def len_bucket(n: int) -> str:
    for lo, hi in LEN_BUCKETS:
        if lo <= n <= hi:
            return str(lo) if lo == hi else f"{lo}-{hi}"
    return "129+"


def to_number(d: Decimal):
    return int(d) if d == d.to_integral_value() and abs(d) < 10 ** 18 else float(d)


def quantile(sorted_vals, q: float):
    if not sorted_vals:
        return None
    pos = q * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    a, b = sorted_vals[lo], sorted_vals[hi]
    return to_number(a + (b - a) * Decimal(str(pos - lo)))


class ColumnStats:
    def __init__(self, name: str, position: int, cfg: dict):
        self.name, self.position, self.cfg = name, position, cfg
        self.count = self.nulls = 0
        self.counts = Counter()
        self.overflow = False
        self.shapes = Counter()
        self.lengths = Counter()
        self.len_min = self.len_max = None
        self.len_sum = 0
        self.is_num = self.is_int = self.is_date = self.is_ts = self.is_bool = True
        self.nmin = self.nmax = None
        self.smin = self.smax = None
        self.sample = []
        self.n_num = 0
        self.rng = random.Random(position)

    def add(self, raw) -> None:
        self.count += 1
        v = (raw or "").strip()
        if v.lower() in self.cfg["null_tokens"]:
            self.nulls += 1
            return
        n = len(v)
        self.len_sum += n
        self.len_min = n if self.len_min is None else min(self.len_min, n)
        self.len_max = n if self.len_max is None else max(self.len_max, n)
        self.lengths[len_bucket(n)] += 1
        if v in self.counts or len(self.counts) < self.cfg["distinct_cap"]:
            self.counts[v] += 1
        else:
            self.overflow = True
        sh = shape(v)
        if sh in self.shapes or len(self.shapes) < self.cfg["pattern_cap"]:
            self.shapes[sh] += 1
        self.smin = v if self.smin is None or v < self.smin else self.smin
        self.smax = v if self.smax is None or v > self.smax else self.smax
        if self.is_num:
            if NUM_RE.match(v):
                try:
                    d = Decimal(v)
                except InvalidOperation:
                    d = None
                if d is None:
                    self.is_num = False
                else:
                    self.is_int = self.is_int and bool(INT_RE.match(v))
                    self.nmin = d if self.nmin is None or d < self.nmin else self.nmin
                    self.nmax = d if self.nmax is None or d > self.nmax else self.nmax
                    self.n_num += 1
                    size = self.cfg["sample_size"]
                    if len(self.sample) < size:
                        self.sample.append(d)
                    else:
                        j = self.rng.randrange(self.n_num)
                        if j < size:
                            self.sample[j] = d
            else:
                self.is_num = False
        self.is_date = self.is_date and bool(DATE_RE.match(v))
        self.is_ts = self.is_ts and bool(TS_RE.match(v))
        self.is_bool = self.is_bool and v.lower() in BOOL_TOKENS

    def inferred_type(self) -> str:
        if self.count == self.nulls:
            return "empty"
        if self.is_bool:
            return "bool"
        if self.is_num:
            return "int" if self.is_int else "decimal"
        if self.is_date:
            return "date"
        if self.is_ts:
            return "timestamp"
        return "str"

    def values(self):
        """The exact distinct value set, or None when the cap was hit."""
        return None if self.overflow else set(self.counts)

    def result(self, sensitive: bool) -> dict:
        non_null = self.count - self.nulls
        kind = self.inferred_type()
        numeric = kind in ("int", "decimal")
        out = {
            "name": self.name, "position": self.position, "inferred_type": kind,
            "count": self.count, "nulls": self.nulls,
            "null_pct": round(100.0 * self.nulls / self.count, 4) if self.count else 0.0,
            "distinct": len(self.counts), "distinct_exact": not self.overflow,
            "min": None, "max": None,
            "length": {"min": self.len_min, "max": self.len_max,
                       "mean": round(self.len_sum / non_null, 4) if non_null else None,
                       "histogram": dict(sorted(self.lengths.items(), key=lambda kv: _bucket_key(kv[0])))},
            "patterns": [[s, n] for s, n in sorted(self.shapes.items(), key=lambda kv: (-kv[1], kv[0]))[:self.cfg["top_n"]]],
            "quantiles": None, "sensitive": sensitive,
            "top_values": "suppressed" if sensitive else
            [[v, n] for v, n in sorted(self.counts.items(), key=lambda kv: (-kv[1], kv[0]))[:self.cfg["top_n"]]],
            "top_values_exact": not self.overflow,
        }
        if not sensitive and non_null:
            if numeric:
                out["min"], out["max"] = to_number(self.nmin), to_number(self.nmax)
            else:
                out["min"], out["max"] = self.smin, self.smax
        elif sensitive:
            out["min"] = out["max"] = "suppressed"
        if sensitive:
            out["length"] = {"min": "suppressed", "max": "suppressed", "mean": "suppressed",
                             "histogram": "suppressed"}
            out["patterns"] = "suppressed"
            out["quantiles"] = "suppressed"
        elif numeric:
            ordered = sorted(self.sample)
            out["quantiles"] = {f"p{int(round(q * 100)):02d}": quantile(ordered, q) for q in self.cfg["quantiles"]}
            out["quantiles_exact"] = self.n_num <= self.cfg["sample_size"]
        return out


def _bucket_key(b: str) -> int:
    return int(b.split("-")[0].rstrip("+"))


def profile_csv(path: Path, cfg: dict, rules, delimiter=None, encoding="utf-8-sig"):
    if not path.is_file():
        raise InputError(f"--csv {path} not found.")
    table = path.stem
    with path.open(encoding=encoding, newline="") as fh:
        if delimiter is None:
            first = fh.readline()
            delimiter = max([",", ";", "|", "\t"], key=first.count) if first.strip() else ","
            fh.seek(0)
        reader = csv.reader(fh, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            raise InputError(f"{path} is empty.")
        header = [h.strip() for h in header]
        dup = [h for h, n in Counter(header).items() if n > 1]
        if dup:
            raise InputError(f"{path}: duplicate header(s) {', '.join(dup)}.")
        cols = [ColumnStats(h, i + 1, cfg) for i, h in enumerate(header)]
        rows = 0
        for row in reader:
            if not any(c.strip() for c in row):
                continue
            rows += 1
            for i, col in enumerate(cols):
                col.add(row[i] if i < len(row) else "")
    columns = [c.result(is_sensitive(rules, table, c.name)) for c in cols]
    keys = [c["name"] for c in columns if c["count"] and c["nulls"] == 0 and c["distinct_exact"]
            and c["distinct"] == c["count"]]
    entry = {"table": table, "source": {"kind": "csv", "path": str(path), "delimiter": delimiter},
             "row_count": rows, "columns": columns, "candidate_keys": keys}
    value_sets = {c.name: (c.values(), c.inferred_type()) for c in cols}
    return entry, value_sets


def candidate_fks(tables, value_sets, cfg) -> list:
    parents = [(t["table"], k) for t in tables for k in t["candidate_keys"]]
    found = []
    for t in tables:
        for col in t["columns"]:
            child_vals, child_type = value_sets[t["table"]][col["name"]]
            if not child_vals or len(child_vals) < cfg["fk_min_distinct"] or child_type in ("empty", "bool"):
                continue
            for ptable, pcol in parents:
                if (ptable, pcol) == (t["table"], col["name"]):
                    continue
                parent_vals, parent_type = value_sets[ptable][pcol]
                if parent_type != child_type or not parent_vals:
                    continue
                contained = len(child_vals & parent_vals) / len(child_vals)
                if contained >= cfg["fk_min_containment"]:
                    found.append({"child_table": t["table"], "child_column": col["name"],
                                  "parent_table": ptable, "parent_column": pcol,
                                  "containment": round(contained, 4), "child_distinct": len(child_vals)})
    return found


# ---------------------------------------------------------------------------------------------- db profile

def load_dialect(name: str) -> dict:
    if name == "sqlite":
        return dict(SQLITE)
    path = HERE / "sql" / f"{name}.json"
    if not path.is_file():
        avail = ", ".join(sorted(["sqlite"] + [p.stem for p in (HERE / "sql").glob("*.json")]))
        raise InputError(f"unknown dialect {name}; available: {avail}.")
    spec = dict(SQLITE)
    spec.update({k: v for k, v in load_json(path, "dialect").items() if not k.startswith("_")})
    return spec


def render(template: str, **kw) -> str:
    for k, v in kw.items():
        template = template.replace("{" + k + "}", str(v))
    return template


def qident(spec: dict, name: str) -> str:
    return spec["quote"].replace("{}", name.replace(spec["quote"][-1], spec["quote"][-1] * 2))


def qtable(spec: dict, table: str) -> str:
    if not IDENT_RE.match(table):
        raise InputError(f"--table {table!r} must be a plain [catalog.]schema.table identifier.")
    return ".".join(qident(spec, p) for p in table.split("."))


def column_sql(spec: dict, table: str, column: str, cfg: dict, sensitive: bool, numeric) -> dict:
    t, c = qtable(spec, table), qident(spec, column)
    if sensitive:
        return {"profile": render(SENSITIVE_PROFILE, col=c, table=t)}
    ln = render(spec["length"], col=c)
    out = {"profile": render(spec["profile"], col=c, len=ln, table=t)}
    out["top"] = render(spec["top"], col=c, table=t, n=int(cfg["top_n"]))
    if spec.get("quantile_expr") and numeric is not False:
        exprs = ", ".join(render(spec["quantile_expr"], p=q, col=c) + f" AS q{i}"
                          for i, q in enumerate(cfg["quantiles"]))
        out["quantiles"] = render(spec["quantile_query"], exprs=exprs, table=t)
    return out


def connect(dbapi: str, database, dsn_env):
    if dbapi == "sqlite":
        import sqlite3
        if not database or not Path(database).is_file():
            raise InputError(f"--database {database} not found.")
        from urllib.parse import quote
        return sqlite3.connect(f"file:{quote(Path(database).resolve().as_posix(), safe='/:')}?mode=ro", uri=True)
    if not dsn_env or dsn_env not in os.environ:
        raise InputError("--dsn-env must name an environment variable holding the connect string.")
    try:
        driver = importlib.import_module(dbapi)
    except ImportError:
        raise InputError(f"DB-API driver module {dbapi} is not installed.")
    return driver.connect(os.environ[dsn_env])


def profile_db(conn, spec, table, cfg, rules):
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM {qtable(spec, table)} WHERE 1=0")
    names = [d[0] for d in cur.description]
    columns, row_count = [], 0
    for pos, name in enumerate(names, 1):
        sens = is_sensitive(rules, table, name)
        sqls = column_sql(spec, table, name, cfg, sens, None)
        cur.execute(sqls["profile"])
        if sens:
            rc, nn, dc = cur.fetchone()
            row_count = rc
            columns.append({
                "name": name, "position": pos, "inferred_type": "empty" if not nn else "str",
                "count": rc, "nulls": rc - nn, "null_pct": round(100.0 * (rc - nn) / rc, 4) if rc else 0.0,
                "distinct": dc, "distinct_exact": True, "min": "suppressed", "max": "suppressed",
                "length": {"min": "suppressed", "max": "suppressed", "mean": "suppressed",
                           "histogram": "suppressed"},
                "patterns": "suppressed", "quantiles": "suppressed", "sensitive": True,
                "top_values": "suppressed", "top_values_exact": True})
            continue
        rc, nn, dc, mn, mx, lmin, lmax, lavg = cur.fetchone()
        row_count = rc
        numeric = isinstance(mn, (int, float, Decimal)) and not isinstance(mn, bool)
        col = {"name": name, "position": pos, "inferred_type": ("decimal" if numeric else "str") if nn else "empty",
               "count": rc, "nulls": rc - nn, "null_pct": round(100.0 * (rc - nn) / rc, 4) if rc else 0.0,
               "distinct": dc, "distinct_exact": True,
               "min": to_number(Decimal(str(mn))) if numeric else mn,
               "max": to_number(Decimal(str(mx))) if numeric else mx,
               "length": {"min": lmin, "max": lmax, "mean": round(float(lavg), 4) if lavg is not None else None,
                          "histogram": None},
               "patterns": None, "quantiles": None, "sensitive": False, "top_values": "suppressed",
               "top_values_exact": True}
        if numeric and all(isinstance(v, int) for v in (mn, mx)):
            col["inferred_type"] = "int"
        cur.execute(sqls["top"])
        col["top_values"] = [[v if isinstance(v, (int, float, str)) else str(v), n] for v, n in cur.fetchall()]
        if numeric and "quantiles" in sqls:
            cur.execute(sqls["quantiles"])
            row = cur.fetchone() or []
            col["quantiles"] = {f"p{int(round(q * 100)):02d}": (None if v is None else to_number(Decimal(str(v))))
                                for q, v in zip(cfg["quantiles"], row)}
        columns.append(col)
    keys = [c["name"] for c in columns if c["count"] and c["nulls"] == 0 and c["distinct"] == c["count"]]
    return {"table": table, "source": {"kind": "db", "dialect": spec["dialect"]}, "row_count": row_count,
            "columns": columns, "candidate_keys": keys}


def compile_sql(spec, table, columns, cfg, rules) -> str:
    lines = [f"-- data_profile.py compile: dialect {spec['dialect']}, table {table}, generated {now()}",
             "-- read-only SELECTs; run each and save the result. Sensitive columns get a count-only query: no values, lengths, patterns or quantiles."]
    for name, dtype in columns:
        numeric = None if dtype is None else dtype.lower().split("(")[0].strip() in NUMERIC_TYPES
        sens = is_sensitive(rules, table, name)
        lines.append(f"\n-- column {name}" + (" (sensitive)" if sens else "") + (f" [{dtype}]" if dtype else ""))
        for kind, sql in column_sql(spec, table, name, cfg, sens, numeric).items():
            note = "  -- numeric columns only" if kind == "quantiles" and numeric is None else ""
            lines.append(f"{sql};{note}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------- diff

def psi(base_top, new_top, base_n, new_n) -> float:
    if not base_n or not new_n:
        return 0.0
    b = {str(v): n / base_n for v, n in base_top}
    a = {str(v): n / new_n for v, n in new_top}
    keys = set(b) | set(a)
    b["__other__"] = max(0.0, 1 - sum(b.values()))
    a["__other__"] = max(0.0, 1 - sum(a.values()))
    total, eps = 0.0, 1e-4
    for k in keys | {"__other__"}:
        p, q = max(b.get(k, 0.0), eps), max(a.get(k, 0.0), eps)
        total += (q - p) * math.log(q / p)
    return round(total, 4)


def diff_profiles(base: dict, new: dict, cfg: dict) -> list:
    d = cfg["drift"]
    out = []

    def add(table, column, kind, b, n, detail=""):
        out.append({"table": table, "column": column, "kind": kind, "base": b, "new": n, "detail": detail})

    btabs = {t["table"]: t for t in base.get("tables", [])}
    ntabs = {t["table"]: t for t in new.get("tables", [])}
    for name in sorted(btabs.keys() - ntabs.keys()):
        add(name, "", "table_removed", "present", "absent")
    for name in sorted(ntabs.keys() - btabs.keys()):
        add(name, "", "table_added", "absent", "present")
    for name in sorted(btabs.keys() & ntabs.keys()):
        bt, nt = btabs[name], ntabs[name]
        brc, nrc = bt.get("row_count") or 0, nt.get("row_count") or 0
        if brc and abs(nrc - brc) / brc > d["row_count_ratio"]:
            add(name, "", "row_count", brc, nrc, f"changed by more than {d['row_count_ratio']:.0%}")
        bcols = {c["name"]: c for c in bt["columns"]}
        ncols = {c["name"]: c for c in nt["columns"]}
        for c in sorted(bcols.keys() - ncols.keys()):
            add(name, c, "column_removed", "present", "absent")
        for c in sorted(ncols.keys() - bcols.keys()):
            add(name, c, "column_added", "absent", "present")
        for c in sorted(bcols.keys() & ncols.keys()):
            bc, nc = bcols[c], ncols[c]
            if bc["inferred_type"] != nc["inferred_type"] and "empty" not in (bc["inferred_type"], nc["inferred_type"]):
                add(name, c, "type_changed", bc["inferred_type"], nc["inferred_type"])
            if abs(nc["null_pct"] - bc["null_pct"]) > d["null_pct_points"]:
                add(name, c, "null_pct", bc["null_pct"], nc["null_pct"], f"moved more than {d['null_pct_points']} points")
            bd, nd = bc["distinct"] or 0, nc["distinct"] or 0
            if bd and abs(nd - bd) / bd > d["distinct_ratio"]:
                add(name, c, "distinct", bd, nd, f"changed by more than {d['distinct_ratio']:.0%}")
            if c in bt.get("candidate_keys", []) and c not in nt.get("candidate_keys", []):
                add(name, c, "key_lost", "unique, no nulls", f"distinct {nd} of {nc['count']}, nulls {nc['nulls']}")
            nums = all(isinstance(x[k], (int, float)) for x in (bc, nc) for k in ("min", "max"))
            if nums and (nc["min"] < bc["min"] or nc["max"] > bc["max"]):
                add(name, c, "range_expanded", f"{bc['min']}..{bc['max']}", f"{nc['min']}..{nc['max']}")
            if isinstance(bc.get("top_values"), list) and isinstance(nc.get("top_values"), list):
                score = psi(bc["top_values"], nc["top_values"], bc["count"] - bc["nulls"], nc["count"] - nc["nulls"])
                if score > d["psi"]:
                    add(name, c, "distribution", "", score, f"top-value PSI above {d['psi']}")
            bp = {s for s, _ in bc["patterns"]} if isinstance(bc.get("patterns"), list) else set()
            np_ = {s for s, _ in nc["patterns"]} if isinstance(nc.get("patterns"), list) else set()
            if bp and np_ and np_ - bp:
                add(name, c, "new_patterns", "", ", ".join(sorted(np_ - bp)[:5]))
    return out


# ---------------------------------------------------------------------------------------------- markdown

def md_cell(v) -> str:
    return str("" if v is None else v).replace("|", "\\|").replace("\n", " ")


def profile_md(doc: dict) -> str:
    lines = [f"# Data profile", "", f"Generated {doc['generated_at']} by data_profile.py {doc['tool_version']}.", ""]
    for t in doc["tables"]:
        lines += [f"## {t['table']}", "", f"Rows: {t['row_count']:,}. Candidate keys: "
                  f"{', '.join(t['candidate_keys']) or 'none'}.", "",
                  "| # | column | type | null % | distinct | min | max | len | top values | patterns |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for c in t["columns"]:
            top = c["top_values"] if c["top_values"] == "suppressed" else \
                ", ".join(f"{v} ({n})" for v, n in c["top_values"][:3])
            pats = c["patterns"] if isinstance(c["patterns"], str) else \
                ", ".join(f"{s} ({n})" for s, n in (c["patterns"] or [])[:3])
            dist = f"{c['distinct']}" + ("" if c["distinct_exact"] else "+")
            ln = c["length"]
            lines.append("| " + " | ".join(md_cell(x) for x in (
                c["position"], c["name"], c["inferred_type"], c["null_pct"], dist, c["min"], c["max"],
                "suppressed" if ln["min"] == "suppressed" else
                f"{ln['min']}-{ln['max']}" if ln["min"] is not None else "", top, pats)) + " |")
        lines.append("")
    fks = doc.get("candidate_foreign_keys") or []
    lines += ["## Candidate foreign keys", ""]
    if fks:
        lines += ["| child | parent | containment | child distinct |", "|---|---|---|---|"]
        lines += [f"| {f['child_table']}.{f['child_column']} | {f['parent_table']}.{f['parent_column']} | "
                  f"{f['containment']} | {f['child_distinct']} |" for f in fks]
    else:
        lines.append("None found.")
    return "\n".join(lines) + "\n"


def diff_md(findings: list, base: str, new: str) -> str:
    lines = ["# Profile drift", "", f"Base `{base}`, new `{new}`. Findings: {len(findings)}.", ""]
    if findings:
        lines += ["| table | column | kind | base | new | detail |", "|---|---|---|---|---|---|"]
        lines += ["| " + " | ".join(md_cell(f[k]) for k in ("table", "column", "kind", "base", "new", "detail")) + " |"
                  for f in findings]
    else:
        lines.append("No drift.")
    return "\n".join(lines) + "\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------------------------- cli

def cmd_profile(a) -> int:
    cfg = load_config(a.config)
    rules = load_sensitive(a.sensitive, cfg.get("sensitive"), a.policy)
    tables, sets = [], {}
    for p in a.csv or []:
        entry, vs = profile_csv(Path(p), cfg, rules, a.delimiter)
        if entry["table"] in sets:
            raise InputError(f"two inputs share the table name {entry['table']}; rename one.")
        tables.append(entry)
        sets[entry["table"]] = vs
    if a.dbapi:
        if not a.table:
            raise InputError("--dbapi needs --table.")
        spec = load_dialect(a.dialect)
        conn = connect(a.dbapi, a.database, a.dsn_env)
        try:
            tables.append(profile_db(conn, spec, a.table, cfg, rules))
        finally:
            conn.close()
    if not tables:
        raise InputError("give --csv or --dbapi.")
    doc = {"tool": "data_profile.py", "tool_version": VERSION, "generated_at": now(), "tables": tables,
           "candidate_foreign_keys": candidate_fks([t for t in tables if t["table"] in sets], sets, cfg)}
    write(Path(a.out_json), json.dumps(doc, indent=1, default=str) + "\n")
    write(Path(a.out_md), profile_md(doc))
    for t in tables:
        print(f"{t['table']}: {t['row_count']:,} rows, {len(t['columns'])} columns, "
              f"keys: {', '.join(t['candidate_keys']) or 'none'}")
    for f in doc["candidate_foreign_keys"]:
        print(f"candidate FK {f['child_table']}.{f['child_column']} -> {f['parent_table']}.{f['parent_column']} "
              f"({f['containment']:.0%})")
    print(f"wrote {a.out_json} and {a.out_md}")
    return 0


def cmd_compile(a) -> int:
    cfg = load_config(a.config)
    rules = load_sensitive(a.sensitive, cfg.get("sensitive"), a.policy)
    spec = load_dialect(a.dialect)
    cols = []
    if a.columns:
        cols = [(c.strip(), None) for c in a.columns.split(",") if c.strip()]
    elif a.columns_csv:
        parts = a.table.split(".")
        with open(a.columns_csv, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                if (r.get("table_name") or "").lower() != parts[-1].lower():
                    continue
                if len(parts) > 1 and (r.get("table_schema") or "").lower() != parts[-2].lower():
                    continue
                cols.append((r["column_name"], r.get("data_type")))
    if not cols:
        raise InputError("no columns: give --columns, or a --columns-csv that lists --table.")
    write(Path(a.out_sql), compile_sql(spec, a.table, cols, cfg, rules))
    print(f"wrote {len(cols)} column(s) of {spec['dialect']} profiling SQL to {a.out_sql}")
    return 0


def cmd_diff(a) -> int:
    cfg = load_config(a.config)
    base, new = load_json(a.base, "--base"), load_json(a.new, "--new")
    findings = diff_profiles(base, new, cfg)
    write(Path(a.out_json), json.dumps({"base": a.base, "new": a.new, "generated_at": now(),
                                        "findings": findings}, indent=1, default=str) + "\n")
    write(Path(a.out_md), diff_md(findings, a.base, a.new))
    for f in findings:
        print(f"DRIFT  {f['kind']:15s} {f['table']}.{f['column']}  {f['base']} -> {f['new']}  {f['detail']}".rstrip())
    print(f"{len(findings)} drift finding(s); wrote {a.out_json} and {a.out_md}")
    return 1 if findings else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("profile")
    p.add_argument("--csv", action="append")
    p.add_argument("--delimiter")
    p.add_argument("--dbapi")
    p.add_argument("--database")
    p.add_argument("--dsn-env")
    p.add_argument("--table")
    p.add_argument("--dialect", default="sqlite")
    p.add_argument("--out-json", default="profile.json")
    p.add_argument("--out-md", default="profile.md")
    c = sub.add_parser("compile")
    c.add_argument("--dialect", required=True)
    c.add_argument("--table", required=True)
    c.add_argument("--columns")
    c.add_argument("--columns-csv")
    c.add_argument("--out-sql", default="profile.sql")
    d = sub.add_parser("diff")
    d.add_argument("--base", required=True)
    d.add_argument("--new", required=True)
    d.add_argument("--out-json", default="profile_diff.json")
    d.add_argument("--out-md", default="profile_diff.md")
    for s in (p, c, d):
        s.add_argument("--config")
    for s in (p, c):
        s.add_argument("--sensitive")
        s.add_argument("--policy", help="the client policy (data-classes); required when --sensitive is a "
                                        "column_classes.csv")
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return {"profile": cmd_profile, "compile": cmd_compile, "diff": cmd_diff}[a.cmd](a)
    except (InputError, PolicyError, ActionError, column_classify.ClassifyError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
