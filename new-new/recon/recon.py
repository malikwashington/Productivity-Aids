#!/usr/bin/env python3
"""recon.py - source vs target reconciliation computed inside the database, drilled only where it differs.

Answers "did every row arrive, unchanged?" without pulling either table out. Each side is reduced to
one row per bucket (a date, or hash(key) mod N): row count, distinct keys, sum / min / max of the
measures, and a sum of per-row hashes. Matching buckets are done. Only mismatched buckets are drilled
into, row by row, up to a cap.

Values are rendered by type before hashing so the comparison holds across platforms: strings trimmed,
decimals at a fixed scale, timestamps as UTC ISO (YYYY-MM-DDTHH:MM:SS), dates as YYYY-MM-DD. The row
text is then the rows lib's rowset_fingerprint text rule, written in SQL: NULL and '' become ~, and
backslash, ~ and | in a value are escaped, in that order, before the fields are joined with |. The
row hash is md5 (or sha256) of that text - functions every supported engine has - so a postgres
source reconciles against a snowflake target, and the md5 equals rowset_fingerprint.row_digest of
the same values.

The diffs CSV is reference-compare's format, written and read by reference-compare's code: kind, key,
column, actual, reference, classification, note, then key_format, with target = actual and
source = reference. Pass the filled-in file back with --classified and its tags carry over to the
same differences, as in reference-compare; a file from either tool works with the other, except on a key with
an empty or NULL part.

Usage:
    python recon.py run     --config recon.json [--sqlite <db> | --source-sqlite <db> --target-sqlite <db>
                            | --connect <module> --connect-env <VAR> | --source-connect ... --target-connect ...]
                            [--out recon_diffs.csv] [--classified <earlier diffs.csv>]
    python recon.py compile --config recon.json --out <dir>
    python recon.py compare --config recon.json --source-buckets s.csv --target-buckets t.csv [--out ...]

Inputs:
    --config        recon JSON (copy recon.example.json): source / target tables (each with optional
                    where and dialect), key, columns with types, measures, bucket, drill_cap, hash,
                    null_distinct_from_empty (default false; see README: keeps NULL apart from '',
                    refused for oracle with exit 2)
    dialects        sqlite built in; postgres, snowflake, databricks, redshift, oracle, sqlserver
                    from <dialect>/dialect.json beside this script
    compile         writes the bucket SQL (and a drill template) per side; nothing is executed.
                    A DBA runs them and exports CSVs, then `compare` diffs the bucket CSVs offline.

Outputs:
    diffs CSV       kinds: bucket_only_in_actual|reference, bucket_row_count, bucket_distinct_keys,
                    bucket_sum, bucket_min, bucket_max, bucket_hash, key_only_in_actual|reference,
                    duplicate_key_in_actual|reference, value, drill_capped
    stdout          bucket summary and a RESULT line

Exit codes: 0 match or every difference classified, 1 unclassified differences, 2 bad input.
Every statement passes a read-only check first (sql_guardrail when sqlglot is present, else built in).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402


def _load_reference_compare():
    """reference-compare owns the diffs CSV format (columns, key format, carrying tags over); recon uses it."""
    spec = importlib.util.spec_from_file_location(
        "reference_compare", str(resolve("reference-compare", "reference_compare", start=HERE)))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    sys.path.insert(0, str(resolve("sql-text", start=HERE)))
    from sql_text import strip  # noqa: E402
    sys.path.insert(0, str(resolve("rows", start=HERE)))
    from rows.rowset_fingerprint import SENTINEL, SEPARATOR, normalise  # noqa: E402
    _reference_compare = _load_reference_compare()
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"recon: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)
InputError = _reference_compare.InputError
read_classified = _reference_compare.read_classified
carry_tags = _reference_compare.carry_tags
join_key = _reference_compare.join_key
KEY_FORMAT = _reference_compare.KEY_FORMAT
FIELDS = _reference_compare.FIELDS


def guardrail_path():
    """sql_guardrail.py of the sql-and-write-gates module, or None (the built-in check then runs)."""
    return resolve("sql-and-write-gates", "sql_guardrail", start=HERE, optional=True,
                   fallback="using the built-in read-only check")

#: How a NULL is shown in a value difference when null_distinct_from_empty keeps it apart from ''.
NULL_SHOWN = "<NULL>"
CLASSES = ("logic", "timing", "data")
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
TYPES = ("string", "int", "decimal", "date", "timestamp")
SQLITE = {
    "quote": "\"",
    "string": "TRIM(CAST({col} AS TEXT))",
    "int": "CASE WHEN {col} = '' THEN NULL ELSE CAST(CAST({col} AS INTEGER) AS TEXT) END",
    # NULL and '' stay NULL (printf would give 0.00), an integer is exact (printf goes through a
    # double), and a negative zero loses its sign: each as rows.rowset_fingerprint.fixed does.
    "decimal": "CASE WHEN {col} IS NULL OR {col} = '' THEN NULL"
               " WHEN typeof({col}) = 'integer' THEN CAST({col} AS TEXT) || '{point}'"
               " WHEN printf('%.{scale}f', {col}) = '-{zero}' THEN '{zero}'"
               " ELSE printf('%.{scale}f', {col}) END",
    "date": "strftime('%Y-%m-%d', {col})",
    "timestamp": "strftime('%Y-%m-%dT%H:%M:%S', {col})",
    "concat": "op",
    "backslash": "char(92)",
    "hash": {"md5": "md5({expr})", "sha256": "sha256({expr})"},
    "hex8_int": "hex_to_int(substr({hex}, 1, 8))",
    "mod": "({a}) % {n}",
    "limit": "{sql} LIMIT {n}",
    "sqlglot": "sqlite",
}


# --- read-only check (copied from dq-assert so this module stands alone) -------------------------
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
            sys.modules.setdefault("sql_guardrail", mod)
            spec.loader.exec_module(mod)
            _GUARD["mod"] = mod if getattr(mod, "sqlglot", None) is not None else None
        except Exception:
            _GUARD["mod"] = None
    return _GUARD["mod"]


def readonly_check(sql: str, dialect: str = "") -> str:
    builtin_readonly(sql)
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


# --- connections ----------------------------------------------------------------------------------
def sqlite_connect(path: Path):
    if not Path(path).is_file():
        raise SystemExit(f"sqlite database {path} not found")
    conn = sqlite3.connect(str(path))
    conn.create_function("md5", 1, lambda s: None if s is None else hashlib.md5(str(s).encode("utf-8")).hexdigest())
    conn.create_function("sha256", 1, lambda s: None if s is None else hashlib.sha256(str(s).encode("utf-8")).hexdigest())
    conn.create_function("hex_to_int", 1, lambda h: None if h is None else int(h, 16))
    return conn


def dbapi_connect(module: str, env_var):
    try:
        drv = importlib.import_module(module)
    except ImportError as e:
        raise SystemExit(f"driver {module} is not installed ({e}); use compile + compare instead")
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


# --- SQL building ---------------------------------------------------------------------------------
def load_dialect(name: str) -> dict:
    if name in ("", "sqlite"):
        return dict(SQLITE)
    path = HERE / name / "dialect.json"
    if not path.is_file():
        raise SystemExit(f"unknown dialect {name}: {path} not found")
    own = json.loads(path.read_text(encoding="utf-8"))
    if "null" in own:
        raise SystemExit(f"dialect {name}: \"null\" is no longer read. NULL and '' follow the rows text rule, "
                         f"which needs \"backslash\": an expression for one backslash character, such as CHR(92)")
    if "backslash" not in own or own.get("concat") not in ("op", "fn"):
        raise SystemExit(f"dialect {name} cannot express the rows text rule: it needs \"backslash\" (an expression "
                         f"for one backslash character, such as CHR(92)) and \"concat\" (\"op\" or \"fn\")")
    d = dict(SQLITE)
    d.update(own)
    return d


def distinct_mode(cfg: dict) -> bool:
    """True when the config asks to keep NULL distinct from '' (the lib's null_distinct_from_empty)."""
    return bool(cfg.get("null_distinct_from_empty", False))


def refuse_distinct_on(dialect: dict) -> None:
    """null_distinct_from_empty on an engine that stores '' as NULL would fold them silently."""
    if dialect.get("empty_is_null"):
        raise SystemExit("null_distinct_from_empty cannot be used with this dialect: it stores '' as NULL, so "
                         "NULL and '' cannot be told apart and the setting would silently fold them. "
                         "Leave the setting off (NULL and '' then hash alike on every engine)")


class Side:
    def __init__(self, cfg: dict, side: dict, dialect: dict):
        self.cfg, self.side, self.d = cfg, side, dialect
        self.distinct = distinct_mode(cfg)
        if self.distinct:
            refuse_distinct_on(dialect)
        self.table = self.ident(side["table"])

    def ident(self, name: str) -> str:
        parts = str(name).split(".")
        if not all(IDENT.match(p) for p in parts):
            raise SystemExit(f"invalid identifier {name!r}")
        q = self.d["quote"]
        return ".".join(f"{q}{p}{q}" for p in parts)

    def value(self, col: dict, expr=None) -> str:
        """The column rendered by its type; NULL stays NULL. Shown in the diffs and fed to field()."""
        raw = expr or self.ident(self.side.get("map", {}).get(col["name"], col["name"]))
        scale = int(col.get("scale", 2))
        zeros = "0" * scale
        point = "." + zeros if scale else ""
        return self.d[col["type"]].format(col=raw, scale=scale, zeros=zeros, point=point, zero="0" + point)

    def cat(self, *parts: str) -> str:
        if self.d["concat"] == "fn":
            return "CONCAT(" + ", ".join(parts) + ")"
        return " || ".join(parts)

    def field(self, col: dict) -> str:
        """rows.rowset_fingerprint.normalise in SQL: escape backslash, then ~, then |; NULL and '' become ~.

        With null_distinct_from_empty only NULL becomes ~ and '' stays '' (COALESCE without the NULLIF).
        """
        b = self.d["backslash"]
        e = self.value(col)
        e = f"REPLACE({e}, {b}, {self.cat(b, b)})"
        for ch in (SENTINEL, SEPARATOR):
            lit = "'" + ch + "'"
            e = f"REPLACE({e}, {lit}, {self.cat(b, lit)})"
        if self.distinct:
            return f"COALESCE({e}, '{SENTINEL}')"
        return f"COALESCE(NULLIF({e}, ''), '{SENTINEL}')"

    def text(self, cols: list) -> str:
        """The fields joined with the lib's separator: the text rowset_fingerprint.row_digest hashes."""
        fields = [self.field(c) for c in cols]
        if len(fields) == 1:
            return fields[0]
        parts = [fields[0]]
        for f in fields[1:]:
            parts += ["'" + SEPARATOR + "'", f]
        return self.cat(*parts)

    def row_text(self) -> str:
        return self.text(self.cfg["columns"])

    def row_hash(self) -> str:
        return self.d["hash"][self.cfg.get("hash", "md5")].format(expr=self.row_text())

    def hash_int(self, expr: str) -> str:
        hexed = self.d["hash"][self.cfg.get("hash", "md5")].format(expr=expr)
        return self.d["hex8_int"].format(hex=hexed)

    def key_cols(self) -> list:
        by = {c["name"]: c for c in self.cfg["columns"]}
        return [by[k] for k in self.cfg["key"]]

    def bucket_expr(self) -> str:
        b = self.cfg["bucket"]
        if b["by"] == "hash":
            keystr = self.text(self.key_cols())
            return self.d["mod"].format(a=self.hash_int(keystr), n=int(b["buckets"]))
        col = {"name": b["column"], "type": "date"}
        e = f"COALESCE({self.value(col)}, '')"
        return f"SUBSTR({e}, 1, 7)" if b.get("grain") == "month" else e

    def where(self, extra=None) -> str:
        parts = [f"({self.side['where']})"] if self.side.get("where") else []
        if extra:
            parts.append(extra)
        return (" WHERE " + " AND ".join(parts)) if parts else ""

    def buckets_sql(self) -> str:
        keystr = self.text(self.key_cols())
        rowstr = self.row_text()
        by = {c["name"]: c for c in self.cfg["columns"]}
        inner = [f"{self.bucket_expr()} AS b", f"{keystr} AS k", f"{self.hash_int(rowstr)} AS h"]
        outer = ["b AS bucket", "COUNT(*) AS row_count", "COUNT(DISTINCT k) AS distinct_keys", "SUM(h) AS row_hash_sum"]
        for i, m in enumerate(self.cfg.get("measures", [])):
            col = by[m]
            raw = self.ident(self.side.get("map", {}).get(m, m))
            inner.append(f"{raw} AS m{i}")
            for agg in ("SUM", "MIN", "MAX"):
                outer.append(f"{self.value(col, f'{agg}(m{i})')} AS {agg.lower()}_{m}")
        return (f"SELECT {', '.join(outer)} FROM (SELECT {', '.join(inner)} FROM {self.table}{self.where()}) x"
                f" GROUP BY b ORDER BY b")

    def drill_sql(self, buckets, cap: int) -> str:
        """The drill query for `buckets`; with None, a template whose IN list is a placeholder."""
        if buckets is None:
            lits = "<mismatched buckets>"
        else:
            lits = ", ".join(str(int(b)) if self.cfg["bucket"]["by"] == "hash" else "'" + str(b).replace("'", "''") + "'"
                             for b in buckets) or "NULL"
        cols = [f"{self.value(c)} AS c{i}" for i, c in enumerate(self.cfg["columns"])]
        sql = f"SELECT {', '.join(cols)} FROM {self.table}{self.where(f'{self.bucket_expr()} IN ({lits})')}"
        return self.d["limit"].format(sql=sql, n=int(cap) + 1)


def load_config(path: Path) -> dict:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"config {path} could not be read ({e})")
    for k in ("source", "target", "key", "columns", "bucket"):
        if not cfg.get(k):
            raise SystemExit(f"config needs \"{k}\"")
    names = [c.get("name") for c in cfg["columns"]]
    for c in cfg["columns"]:
        c.setdefault("type", "string")
        if c["type"] not in TYPES:
            raise SystemExit(f"column {c.get('name')}: type must be one of {', '.join(TYPES)}")
    for k in cfg["key"] + cfg.get("measures", []):
        if k not in names:
            raise SystemExit(f"{k} is a key or measure but not in \"columns\"")
    for m in cfg.get("measures", []):
        if next(c for c in cfg["columns"] if c["name"] == m)["type"] not in ("int", "decimal"):
            raise SystemExit(f"measure {m} must be int or decimal")
    b = cfg["bucket"]
    if b.get("by") not in ("date", "hash") or (b["by"] == "hash" and not b.get("buckets")) \
            or (b["by"] == "date" and not b.get("column")):
        raise SystemExit("bucket needs {\"by\": \"hash\", \"buckets\": N} or {\"by\": \"date\", \"column\": c}")
    if not isinstance(cfg.get("null_distinct_from_empty", False), bool):
        raise SystemExit("null_distinct_from_empty must be true or false")
    if distinct_mode(cfg):                 # here, so compare refuses it as compile and run do
        for name in ("source", "target"):
            refuse_distinct_on(load_dialect(cfg[name].get("dialect", cfg.get("dialect", "sqlite"))))
    cfg.setdefault("drill_cap", 1000)
    if cfg.get("hash", "md5") not in ("md5", "sha256"):
        raise SystemExit("hash must be md5 or sha256")
    return cfg


def make_sides(cfg: dict):
    top = cfg.get("dialect", "sqlite")
    return {name: Side(cfg, cfg[name], load_dialect(cfg[name].get("dialect", top))) for name in ("source", "target")}


def query(conn, sql: str, dialect: dict, keep_null: bool = False) -> list:
    try:
        readonly_check(sql, dialect.get("sqlglot", ""))
    except ValueError as e:
        raise SystemExit(f"refused by the read-only check ({e}): {sql[:200]}")
    cur = conn.cursor()
    cur.execute(sql)
    cols = [d[0].lower() for d in cur.description]
    blank = None if keep_null else ""
    return [dict(zip(cols, [blank if v is None else str(v).strip() for v in r])) for r in cur.fetchall()]


# --- comparing ------------------------------------------------------------------------------------
def num_eq(a: str, b: str) -> bool:
    """Equal as text, or as exact decimals (engines differ on 5 vs 5.0 vs 5.00)."""
    if a == b:
        return True
    try:
        return Decimal(a) == Decimal(b)
    except (InvalidOperation, ValueError):
        return False


def compare_buckets(src: list, tgt: list, measures: list):
    s, t = {r["bucket"]: r for r in src}, {r["bucket"]: r for r in tgt}
    diffs, bad = [], []
    for b in sorted(t.keys() - s.keys()):
        diffs.append({"kind": "bucket_only_in_actual", "key": b, "actual": t[b]["row_count"]})
        bad.append(b)
    for b in sorted(s.keys() - t.keys()):
        diffs.append({"kind": "bucket_only_in_reference", "key": b, "reference": s[b]["row_count"]})
        bad.append(b)
    for b in sorted(s.keys() & t.keys(), key=lambda x: (len(x), x)):
        sr, tr, found = s[b], t[b], False
        checks = [("bucket_row_count", "row_count", ""), ("bucket_distinct_keys", "distinct_keys", "")]
        checks += [(f"bucket_{agg}", f"{agg}_{m}", m) for m in measures for agg in ("sum", "min", "max")]
        for kind, field, col in checks:
            if not num_eq(sr.get(field, ""), tr.get(field, "")):
                diffs.append({"kind": kind, "key": b, "column": col, "actual": tr.get(field, ""), "reference": sr.get(field, "")})
                found = True
        if not found and not num_eq(sr["row_hash_sum"], tr["row_hash_sum"]):
            diffs.append({"kind": "bucket_hash", "key": b, "actual": tr["row_hash_sum"], "reference": sr["row_hash_sum"],
                          "note": "same counts and sums, different row content"})
            found = True
        if found:
            bad.append(b)
    return diffs, bad


def compare_rows(src: list, tgt: list, cfg: dict) -> list:
    names = [c["name"] for c in cfg["columns"]]
    kidx = [names.index(k) for k in cfg["key"]]
    distinct = distinct_mode(cfg)
    diffs = []

    def shown(v):
        return NULL_SHOWN if v is None else v

    # lib text of a key -> its values, None for NULL (and for '' unless null_distinct_from_empty). The lib text is
    # also `_legacy`: the key as recon wrote it before key_format, which old diffs files are matched on.
    parts = {}

    def index(rows, side):
        out, dup = {}, Counter()
        for r in rows:
            vals = [r[f"c{i}"] for i in range(len(names))]
            k = SEPARATOR.join(normalise(vals[i], null_distinct_from_empty=distinct) for i in kidx)
            parts[k] = tuple(None if vals[i] is None or (vals[i] == "" and not distinct) else str(vals[i])
                             for i in kidx)
            if k in out:
                dup[k] += 1
            out.setdefault(k, vals)
        for k, n in dup.items():
            diffs.append({"kind": f"duplicate_key_in_{side}", "_parts": parts[k], "_legacy": k, side: n + 1})
        return out
    s, t = index(src, "reference"), index(tgt, "actual")
    for k in sorted(t.keys() - s.keys()):
        diffs.append({"kind": "key_only_in_actual", "_parts": parts[k], "_legacy": k})
    for k in sorted(s.keys() - t.keys()):
        diffs.append({"kind": "key_only_in_reference", "_parts": parts[k], "_legacy": k})
    for k in sorted(s.keys() & t.keys()):
        for i, name in enumerate(names):
            if i not in kidx and s[k][i] != t[k][i]:
                d = {"kind": "value", "_parts": parts[k], "_legacy": k, "column": name, "actual": shown(t[k][i]),
                     "reference": shown(s[k][i])}
                if None in (s[k][i], t[k][i]):
                    d["note"] = "NULL on one side only (null_distinct_from_empty)"
                diffs.append(d)
    return diffs


def read_bucket_csv(path: Path) -> list:
    if not path.is_file():
        raise SystemExit(f"bucket file {path} not found")
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]


def finish(diffs: list, out: Path, classified, n_src: int, n_tgt: int, n_buckets: int) -> int:
    for d in diffs:
        if "_parts" not in d:   # a bucket, or the bucket list of drill_capped: one key part, written as is before
            d["_legacy"] = d.pop("key", "")
            d["_parts"] = (d["_legacy"],)
    carry_tags(diffs, classified)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(diffs)
    print(f"Rows: target (actual) {n_tgt:,}, source (reference) {n_src:,}; buckets compared {n_buckets}")
    if not diffs:
        print("RESULT: match (no differences)")
        return 0
    print("Differences: " + ", ".join(f"{k} {v:,}" for k, v in Counter(d["kind"] for d in diffs).most_common()))
    unclassified = sum(1 for d in diffs if not d["classification"])
    print(f"Diffs written to {out}; fill in classification ({' | '.join(CLASSES)}) and note, then re-run with --classified")
    print("RESULT: " + (f"{unclassified:,} unclassified differences" if unclassified else "all differences classified"))
    return 1 if unclassified else 0


def total(rows: list) -> int:
    return sum(int(float(r.get("row_count") or 0)) for r in rows)


def run(cfg: dict, conns: dict, out: Path, classified) -> int:
    sides = make_sides(cfg)
    rows = {n: query(conns[n], sides[n].buckets_sql(), sides[n].d) for n in sides}
    diffs, bad = compare_buckets(rows["source"], rows["target"], cfg.get("measures", []))
    if bad:
        cap = int(cfg["drill_cap"])
        drilled = {n: query(conns[n], sides[n].drill_sql(bad, cap), sides[n].d, keep_null=distinct_mode(cfg))
                   for n in sides}
        capped = [n for n in drilled if len(drilled[n]) > cap]
        for n in capped:
            drilled[n] = drilled[n][:cap]
        diffs += compare_rows(drilled["source"], drilled["target"], cfg)
        if capped:  # one row, whichever sides are capped: every row written has an identity unique in the file
            names = " and ".join("reference" if n == "source" else "actual" for n in capped)
            diffs.append({"kind": "drill_capped", "key": ",".join(bad[:20]), "note":
                          f"{names} side{'s have' if len(capped) > 1 else ' has'} more than {cap} rows in the "
                          f"mismatched buckets; row-level diffs are partial. Narrow with where, or more buckets."})
    seen = len(set(r["bucket"] for r in rows["source"]) | set(r["bucket"] for r in rows["target"]))
    return finish(diffs, out, classified, total(rows["source"]), total(rows["target"]), seen)


def compile_out(cfg: dict, out: Path) -> None:
    sides = make_sides(cfg)
    out.mkdir(parents=True, exist_ok=True)
    for name, side in sides.items():
        sql = side.buckets_sql()
        readonly_check(sql, side.d.get("sqlglot", ""))
        (out / f"{name}_buckets.sql").write_text(
            f"-- {name} buckets ({side.side['table']}). Export the result as {name}_buckets.csv with a header row,\n"
            f"-- then: python recon.py compare --config <config> --source-buckets source_buckets.csv "
            f"--target-buckets target_buckets.csv\n{sql};\n", encoding="utf-8")
        drill = side.drill_sql(None, cfg["drill_cap"])
        (out / f"{name}_drill_template.sql").write_text(
            f"-- replace <mismatched buckets> with the bucket keys from the diffs CSV\n{drill};\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_cmp = sub.add_parser("compare")
    p_cpl = sub.add_parser("compile")
    for p in (p_run, p_cmp, p_cpl):
        p.add_argument("--config", type=Path, required=True)
    for p in (p_run, p_cmp):
        p.add_argument("--out", type=Path, default=Path("recon_diffs.csv"))
        p.add_argument("--classified", type=Path)
    p_cpl.add_argument("--out", type=Path, required=True)
    for flag in ("--sqlite", "--source-sqlite", "--target-sqlite"):
        p_run.add_argument(flag, type=Path)
    for flag in ("--connect", "--connect-env", "--source-connect", "--source-connect-env",
                 "--target-connect", "--target-connect-env"):
        p_run.add_argument(flag)
    p_cmp.add_argument("--source-buckets", type=Path, required=True)
    p_cmp.add_argument("--target-buckets", type=Path, required=True)
    a = ap.parse_args(argv)
    conns = {}
    try:
        cfg = load_config(a.config)
        if a.cmd == "compile":
            compile_out(cfg, a.out)
            print(f"wrote bucket and drill SQL for source and target to {a.out}")
            return 0
        if a.cmd == "compare":
            src, tgt = read_bucket_csv(a.source_buckets), read_bucket_csv(a.target_buckets)
            diffs, bad = compare_buckets(src, tgt, cfg.get("measures", []))
            if bad:
                print(f"{len(bad)} mismatched bucket(s): run the drill templates for: {', '.join(bad[:50])}")
            return finish(diffs, a.out, a.classified, total(src), total(tgt), len({r['bucket'] for r in src + tgt}))
        for side in ("source", "target"):
            sq = getattr(a, f"{side}_sqlite") or a.sqlite
            mod = getattr(a, f"{side}_connect") or a.connect
            env = getattr(a, f"{side}_connect_env") or a.connect_env
            if sq:
                conns[side] = sqlite_connect(sq)
            elif mod:
                conns[side] = dbapi_connect(mod, env)
            else:
                raise SystemExit(f"no connection for {side}: use --sqlite, --{side}-sqlite or --connect")
        return run(cfg, conns, a.out, a.classified)
    except (SystemExit, InputError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    finally:
        for c in conns.values():
            c.close()


if __name__ == "__main__":
    sys.exit(main())
