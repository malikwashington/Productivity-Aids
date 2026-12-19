#!/usr/bin/env python3
"""load_patterns.py - render idempotent load SQL (full refresh, incremental, merge, CDC, SCD2) from one JSON spec.

Answers "what is the load SQL for this table, and is it safe to run twice?". Every pattern is written
so that a replay of the same batch converges to the same target state:

  - the source is de-duplicated by key (latest row by `order_column` wins; rows with a NULL key are
    rejected and counted), so a batch that arrives twice, or contains a key twice, cannot double-load;
  - merge/upsert only touches rows whose non-key columns actually changed (null-safe comparison);
  - incremental derives its watermark from MAX(target.<column>), never from "when the job ran", so a
    failed run re-reads the same window and the lookback re-reads late arrivals harmlessly;
  - CDC keeps only the latest event per key (by sequence) and, when the sequence column is stored on
    the target, never lets an older event overwrite a newer one;
  - SCD2 closes the current row and opens the new one in ONE transaction, compares a row hash of the
    tracked columns, and ignores a stale replay (effective time not after the current version).

Patterns: full_refresh | incremental | merge | cdc | scd2
Dialects: ansi (MERGE, reference), sqlite (ON CONFLICT, executed by the tests), and vendor dialects
loaded from <dialect>/dialect.py: postgres, redshift, snowflake, databricks. aws/ holds a Glue job
that applies the redshift rendering.

Usage:
    python load_patterns.py render  --spec spec.json [--dialect ansi] [--run-id ID] [--out load.sql]
    python load_patterns.py ddl     [--dialect ansi] [--spec spec.json]
    python load_patterns.py checks  --spec spec.json [--dialect ansi] [--db file.sqlite]
    python load_patterns.py run     --spec spec.json --db file.sqlite [--run-id ID] [--apply]
    python load_patterns.py dialects

Inputs:
    --spec      load spec JSON (see load-patterns.example.json): pattern, source, target, columns,
                keys, order_column, and the per-pattern block (watermark / cdc / scd2 / full_refresh)
    --dialect   output dialect (default: the spec's "dialect", else ansi)
    --run-id    id written to load_audit (default: <job>-<UTC timestamp>)
    --db        sqlite file: `run` executes the sqlite rendering there (only with --apply);
                `checks` evaluates the checks there

Outputs:
    render   the load script (stdout or --out); ddl  watermark + load_audit DDL
    checks   dq-assert-style JSON: each check is a query that must return zero rows
    run      without --apply prints the script it would execute

Exit codes: 0 ok, 1 a check returned rows, 2 bad spec / input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")
PATTERNS = ("full_refresh", "incremental", "merge", "cdc", "scd2")
VENDOR_DIALECTS = ("postgres", "redshift", "snowflake", "databricks")


class SpecError(ValueError):
    pass


def ident(name, what="identifier"):
    if not isinstance(name, str) or not IDENT.match(name):
        raise SpecError(f"invalid {what}: {name!r} (letters, digits, _ and $; up to catalog.schema.table)")
    return name


def lit(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def bare(name: str) -> str:
    return name.split(".")[-1]


def sibling(name: str, suffix: str) -> str:
    return name + suffix  # same schema as the target: sch.t -> sch.t__new


def parse_lookback(v) -> int:
    if v in (None, "", 0):
        return 0
    if isinstance(v, int) and v >= 0:
        return v
    m = re.fullmatch(r"(\d+)\s*([smhd])", str(v).strip())
    if not m:
        raise SpecError(f"invalid lookback {v!r}: use seconds or e.g. '30m', '6h', '2d'")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


class Spec:
    def __init__(self, d: dict):
        if not isinstance(d, dict):
            raise SpecError("spec must be a JSON object")
        self.pattern = d.get("pattern")
        if self.pattern not in PATTERNS:
            raise SpecError(f"pattern must be one of {PATTERNS}, got {self.pattern!r}")
        for k in ("source", "target", "columns"):
            if not d.get(k):
                raise SpecError(f"spec needs {k!r}")
        self.source, self.target = ident(d["source"], "source"), ident(d["target"], "target")
        self.columns = [ident(c, "column") for c in d["columns"]]
        self.keys = [ident(k, "key") for k in d.get("keys") or []]
        if self.pattern != "full_refresh" and not self.keys:
            raise SpecError(f"pattern {self.pattern} needs 'keys'")
        missing = [k for k in self.keys if k not in self.columns]
        if missing:
            raise SpecError(f"keys not in columns: {missing}")
        self.order = d.get("order_column")
        if self.order:
            ident(self.order, "order_column")
        self.tiebreak = [ident(c, "tiebreak column") for c in d.get("tiebreak_columns") or []]
        self.job = str(d.get("job_name") or f"load_{bare(self.target)}")
        self.audit_table = ident(d.get("audit_table", "load_audit"))
        self.watermark_table = ident(d.get("watermark_table", "load_watermark"))
        self.stage = "stg__" + bare(self.target)
        self.dialect = d.get("dialect", "ansi")
        wm = d.get("watermark") or {}
        self.wm_col = wm.get("column")
        self.lookback = parse_lookback(wm.get("lookback", 0))
        self.wm_initial = str(wm.get("initial", "1900-01-01 00:00:00"))
        cdc = d.get("cdc") or {}
        self.op_col = ident(cdc.get("op_column", "op"))
        self.seq_col = ident(cdc.get("seq_column", "seq"))
        self.delete_value = str(cdc.get("delete_value", "D"))
        s2 = d.get("scd2") or {}
        self.tracked = [ident(c) for c in s2.get("tracked") or [c for c in self.columns if c not in self.keys]]
        self.effective = ident(s2.get("effective_column") or self.order or "", "scd2.effective_column") \
            if self.pattern == "scd2" else None
        self.valid_from = ident(s2.get("valid_from", "valid_from"))
        self.valid_to = ident(s2.get("valid_to", "valid_to"))
        self.is_current = ident(s2.get("is_current", "is_current"))
        self.hash_col = ident(s2.get("hash_column", "row_hash"))
        self.end_of_time = str(s2.get("end_of_time", "9999-12-31 00:00:00"))
        self.fr_method = (d.get("full_refresh") or {}).get("method")
        if self.pattern in ("incremental", "merge", "scd2") and not self.order:
            raise SpecError(f"pattern {self.pattern} needs 'order_column' to de-duplicate the source")
        if self.pattern == "incremental":
            if not self.wm_col or self.wm_col not in self.columns:
                raise SpecError("incremental needs watermark.column, and it must be in columns")
        if self.pattern == "scd2":
            if self.effective not in self.columns:
                raise SpecError("scd2 effective_column (default: order_column) must be in columns")
            bad = [c for c in self.tracked if c not in self.columns]
            if bad:
                raise SpecError(f"scd2.tracked not in columns: {bad}")


# full refresh empties the target on purpose; tell ../sql-lint why (it requires a reason)
def FULL_TABLE_OK(rule: str) -> str:
    return (f'-- sql-lint: disable={rule} '
            'reason="full refresh: whole-table replace inside one transaction or one atomic statement"')


class Ansi:
    """Reference dialect: MERGE. Subclasses override the primitives, not the patterns."""
    name = "ansi"
    TRUE, FALSE = "TRUE", "FALSE"
    text_type, key_type, ts_type, int_type = "VARCHAR(4000)", "VARCHAR(200)", "TIMESTAMP", "BIGINT"
    full_refresh_default = "swap"
    audit_status = "applied"
    scd2_comment = "-- close the current version and open the new one: same transaction"
    notes: tuple = ()

    def __init__(self, spec: Spec, run_id: str):
        self.s, self.run_id = spec, run_id

    # ---- primitives -------------------------------------------------------------------------
    def begin(self):
        return ["BEGIN;"]

    def commit(self):
        return ["COMMIT;"]

    def ne(self, a, b):
        return f"{a} IS DISTINCT FROM {b}"

    def cast_text(self, e):
        return f"CAST({e} AS {self.text_type})"

    def row_hash(self, exprs):
        return "MD5(" + " || '|' || ".join(f"COALESCE({self.cast_text(e)}, '~')" for e in exprs) + ")"

    def ts_lit(self, v):
        return f"CAST({lit(v)} AS TIMESTAMP)"

    def ts_minus(self, e, secs):
        return f"CAST({e} AS TIMESTAMP) - INTERVAL '{secs}' SECOND"

    def create_stage(self, name, select):
        return [f"DROP TABLE IF EXISTS {name};", f"CREATE TEMPORARY TABLE {name} AS\n{select};"]

    def drop_stage(self, name):
        return [f"DROP TABLE IF EXISTS {name};"]

    @classmethod
    def pk(cls, cols):
        return f",\n  PRIMARY KEY ({', '.join(cols)})"

    def km(self, a, b, keys=None):
        return " AND ".join(f"{a}.{k} = {b}.{k}" for k in (keys or self.s.keys))

    def changed(self, a, b, cols):
        return "(" + " OR ".join(self.ne(f"{a}.{c}", f"{b}.{c}") for c in cols) + ")" if cols else "1=0"

    def merge(self, tgt, rel, cols, keys, compare, guard=None, delete_cond=None, insert_cond=None):
        on = self.km("t", "s", keys)
        g = f" AND {guard('t', 's')}" if guard else ""
        nonkey = [c for c in cols if c not in keys]
        out = [f"MERGE INTO {tgt} t\nUSING {rel} s\n  ON {on}"]
        if delete_cond:
            out.append(f"WHEN MATCHED AND {delete_cond}{g} THEN DELETE")
        if nonkey:
            upd_cond = f"NOT ({delete_cond}) AND " if delete_cond else ""
            out.append(f"WHEN MATCHED AND {upd_cond}{self.changed('t', 's', compare)}{g} THEN UPDATE SET "
                       + ", ".join(f"{c} = s.{c}" for c in nonkey))
        ins = f" AND {insert_cond}" if insert_cond else ""
        out.append(f"WHEN NOT MATCHED{ins} THEN INSERT ({', '.join(cols)})\n  VALUES ({', '.join('s.' + c for c in cols)});")
        return ["\n".join(out)]

    def upsert(self, tgt, rel, cols, keys, compare, guard=None):
        return self.merge(tgt, rel, cols, keys, compare, guard)

    def cdc_apply(self, tgt, stage, cols, guard):
        s = self.s
        is_del = f"s.{s.op_col} = {lit(s.delete_value)}"
        return self.merge(tgt, stage, cols, s.keys, [c for c in cols if c not in s.keys], guard,
                          delete_cond=is_del, insert_cond=f"NOT ({is_del})")

    def close_current(self, tgt, stage):
        s = self.s
        return [f"MERGE INTO {tgt} t\nUSING {stage} s\n  ON {self.km('t', 's')} AND t.{s.is_current} = {self.TRUE}\n"
                f"WHEN MATCHED AND s.row_hash__ <> t.{s.hash_col} AND s.{s.effective} > t.{s.valid_from} THEN UPDATE SET "
                f"{s.valid_to} = s.{s.effective}, {s.is_current} = {self.FALSE};"]

    def replace(self, tgt, select):
        return [f"{FULL_TABLE_OK('delete-without-where')}\nDELETE FROM {tgt};", f"INSERT INTO {tgt} ({', '.join(self.s.columns)})\nSELECT {', '.join(self.s.columns)} FROM (\n{select}\n) x;"]

    def swap(self, tgt, select, audit):
        new, old = sibling(tgt, "__new"), sibling(tgt, "__old")
        return ([f"DROP TABLE IF EXISTS {new};", f"CREATE TABLE {new} AS\n{select};",
                 f"CREATE TABLE IF NOT EXISTS {tgt} AS SELECT * FROM {new} WHERE 1=0;"]
                + self.begin() + audit(new) + [f"DROP TABLE IF EXISTS {old};",
                                               f"ALTER TABLE {tgt} RENAME TO {bare(old)};",
                                               f"ALTER TABLE {new} RENAME TO {bare(tgt)};"]
                + self.commit() + [f"DROP TABLE IF EXISTS {old};"])

    # ---- building blocks shared by every dialect --------------------------------------------
    def stage_select(self, extra=(), where=None, order=None, hash_cols=None):
        s = self.s
        cols = s.columns + [c for c in extra if c not in s.columns]
        if not s.keys:
            return f"SELECT {', '.join(cols)}\nFROM {s.source} src" + (f"\nWHERE {where}" if where else "")
        conds = [f"src.{k} IS NOT NULL" for k in s.keys] + ([where] if where else [])
        order_by = ", ".join(f"src.{c} DESC" for c in [order or s.order] + s.tiebreak if c)
        sel = ", ".join(f"d.{c}" for c in cols)
        if hash_cols:
            sel += f",\n       {self.row_hash(['d.' + c for c in hash_cols])} AS row_hash__"
        return (f"SELECT {sel}\nFROM (\n  SELECT {', '.join('src.' + c for c in cols)},\n"
                f"         ROW_NUMBER() OVER (PARTITION BY {', '.join('src.' + k for k in s.keys)} "
                f"ORDER BY {order_by}) AS rn__\n  FROM {s.source} src\n  WHERE {' AND '.join(conds)}\n) d\nWHERE d.rn__ = 1")

    def audit(self, read, ins, upd, dele, rej):
        s = self.s
        return [f"INSERT INTO {s.audit_table} (run_id, job_name, pattern, target_table, logged_at, rows_read, "
                f"rows_inserted, rows_updated, rows_deleted, rows_rejected, status)\n"
                f"SELECT {lit(self.run_id)}, {lit(s.job)}, {lit(s.pattern)}, {lit(s.target)}, CURRENT_TIMESTAMP,\n"
                f"  ({read}),\n  ({ins}),\n  ({upd}),\n  ({dele}),\n  ({rej}),\n  {lit(self.audit_status)};"]

    def window(self):
        s = self.s
        if s.pattern != "incremental":
            return None
        wm = (f"(SELECT COALESCE(MAX(watermark_value), {lit(s.wm_initial)}) FROM {s.watermark_table} "
              f"WHERE job_name = {lit(s.job)})")
        return f"src.{s.wm_col} > {self.ts_minus(wm, s.lookback)}"

    def counts_src(self, where):
        s = self.s
        w = f" WHERE {where}" if where else ""
        nullkey = " OR ".join(f"src.{k} IS NULL" for k in s.keys) or "1=0"
        rej = f"SELECT COUNT(*) FROM {s.source} src WHERE ({nullkey})" + (f" AND {where}" if where else "")
        return f"SELECT COUNT(*) FROM {s.source} src{w}", rej

    def watermark_update(self):
        s = self.s
        rel = (f"(SELECT {lit(s.job)} AS job_name, {self.cast_text('m.mx')} AS watermark_value, "
               f"CURRENT_TIMESTAMP AS updated_at\n   FROM (SELECT MAX({s.wm_col}) AS mx FROM {s.target}) m "
               f"WHERE m.mx IS NOT NULL)")
        return self.upsert(s.watermark_table, rel, ["job_name", "watermark_value", "updated_at"],
                           ["job_name"], ["watermark_value"])

    # ---- patterns ---------------------------------------------------------------------------
    def header(self):
        s = self.s
        lines = [f"-- load-patterns: pattern={s.pattern} dialect={self.name} job={s.job} run_id={self.run_id}",
                 f"-- source={s.source} target={s.target} keys={','.join(s.keys) or '-'}",
                 "-- Idempotent: re-running this script with the same source converges to the same target."]
        return lines + [f"-- NOTE: {n}" for n in self.notes]

    def render(self) -> str:
        body = getattr(self, "p_" + self.s.pattern)()
        return "\n".join(self.header()) + "\n\n" + "\n\n".join(body) + "\n"

    def p_full_refresh(self):
        s = self.s
        method = s.fr_method or self.full_refresh_default
        select = self.stage_select()
        read, rej = self.counts_src(None)
        if method == "swap":
            def audit(new):
                return self.audit(read, f"SELECT COUNT(*) FROM {new}", "SELECT 0",
                                  f"SELECT COUNT(*) FROM {s.target}", rej)
            return self.swap(s.target, select, audit)
        if method != "replace":
            raise SpecError(f"full_refresh.method must be swap or replace, got {method!r}")
        audit = self.audit(read, f"SELECT COUNT(*) FROM ({select}) n", "SELECT 0",
                           f"SELECT COUNT(*) FROM {s.target}", rej)
        return self.begin() + audit + self.replace(s.target, select) + self.commit()

    def _upsert_pattern(self, where):
        s, st = self.s, self.s.stage
        nonkey = [c for c in s.columns if c not in s.keys]
        read, rej = self.counts_src(where)
        ins = f"SELECT COUNT(*) FROM {st} s WHERE NOT EXISTS (SELECT 1 FROM {s.target} t WHERE {self.km('t', 's')})"
        upd = (f"SELECT COUNT(*) FROM {st} s WHERE EXISTS (SELECT 1 FROM {s.target} t WHERE {self.km('t', 's')} "
               f"AND {self.changed('t', 's', nonkey)})")
        out = self.create_stage(st, self.stage_select(where=where)) + self.begin()
        out += self.audit(read, ins, upd, "SELECT 0", rej)
        out += self.upsert(s.target, st, s.columns, s.keys, nonkey)
        if s.pattern == "incremental":
            out += self.watermark_update()
        return out + self.commit() + self.drop_stage(st)

    def p_merge(self):
        return self._upsert_pattern(None)

    def p_incremental(self):
        return self._upsert_pattern(self.window())

    def p_cdc(self):
        s, st = self.s, self.s.stage
        cols = s.columns
        nonkey = [c for c in cols if c not in s.keys]
        guard = (lambda t, x: f"{t}.{s.seq_col} <= {x}.{s.seq_col}") if s.seq_col in cols else None
        g = f" AND {guard('t', 's')}" if guard else ""
        is_del, not_del = f"s.{s.op_col} = {lit(s.delete_value)}", f"s.{s.op_col} <> {lit(s.delete_value)}"
        read, rej = self.counts_src(None)
        ins = f"SELECT COUNT(*) FROM {st} s WHERE {not_del} AND NOT EXISTS (SELECT 1 FROM {s.target} t WHERE {self.km('t', 's')})"
        upd = (f"SELECT COUNT(*) FROM {st} s WHERE {not_del} AND EXISTS (SELECT 1 FROM {s.target} t "
               f"WHERE {self.km('t', 's')} AND {self.changed('t', 's', nonkey)}{g})")
        dele = f"SELECT COUNT(*) FROM {st} s WHERE {is_del} AND EXISTS (SELECT 1 FROM {s.target} t WHERE {self.km('t', 's')}{g})"
        out = self.create_stage(st, self.stage_select(extra=[s.op_col, s.seq_col], order=s.seq_col)) + self.begin()
        out += self.audit(read, ins, upd, dele, rej)
        out += self.cdc_apply(s.target, st, cols, guard)
        return out + self.commit() + self.drop_stage(st)

    def scd2_open(self, tgt, stage):
        s = self.s
        cols = s.columns + [s.hash_col, s.valid_from, s.valid_to, s.is_current]
        vals = [f"s.{c}" for c in s.columns] + ["s.row_hash__", f"s.{s.effective}", self.ts_lit(s.end_of_time), self.TRUE]
        return [f"INSERT INTO {tgt} ({', '.join(cols)})\nSELECT {', '.join(vals)}\nFROM {stage} s\n"
                f"WHERE NOT EXISTS (SELECT 1 FROM {tgt} t WHERE {self.km('t', 's')} AND t.{s.is_current} = {self.TRUE});"]

    def scd2_counts(self):
        s, st, t = self.s, self.s.stage, self.s.target
        cur = f"{self.km('t', 's')} AND t.{s.is_current} = {self.TRUE}"
        opened = (f"SELECT COUNT(*) FROM {st} s WHERE NOT EXISTS (SELECT 1 FROM {t} t WHERE {cur} AND "
                  f"(t.{s.hash_col} = s.row_hash__ OR t.{s.valid_from} >= s.{s.effective}))")
        closed = (f"SELECT COUNT(*) FROM {st} s WHERE EXISTS (SELECT 1 FROM {t} t WHERE {cur} AND "
                  f"t.{s.hash_col} <> s.row_hash__ AND s.{s.effective} > t.{s.valid_from})")
        return opened, closed

    def scd2_apply(self, tgt, stage):
        return self.close_current(tgt, stage) + self.scd2_open(tgt, stage)

    def p_scd2(self):
        s, st = self.s, self.s.stage
        read, rej = self.counts_src(None)
        opened, closed = self.scd2_counts()
        out = self.create_stage(st, self.stage_select(hash_cols=s.tracked)) + self.begin()
        out += self.audit(read, opened, closed, "SELECT 0", rej)
        out += [self.scd2_comment]
        out += self.scd2_apply(s.target, st)
        return out + self.commit() + self.drop_stage(st)

    # ---- DDL and checks ---------------------------------------------------------------------
    @classmethod
    def ddl(cls, wm_table="load_watermark", audit_table="load_audit") -> str:
        k, ts, n = cls.key_type, cls.ts_type, cls.int_type
        counts = ",\n".join(f"  rows_{c} {n}" for c in ("read", "inserted", "updated", "deleted", "rejected"))
        return (f"CREATE TABLE IF NOT EXISTS {wm_table} (\n  job_name {k} NOT NULL,\n  watermark_value {k},\n"
                f"  updated_at {ts}{cls.pk(['job_name'])}\n);\n\n"
                f"CREATE TABLE IF NOT EXISTS {audit_table} (\n  run_id {k} NOT NULL,\n  job_name {k} NOT NULL,\n"
                f"  pattern {k},\n  target_table {k},\n  logged_at {ts},\n{counts},\n  status {k}\n);\n")

    def checks(self) -> list:
        s, t = self.s, self.s.target
        keys = ", ".join(s.keys)
        out = []
        if s.pattern != "scd2" and s.keys:
            out.append({"id": f"{bare(t)}_unique_key", "table": t, "severity": "error", "expect": "zero_rows",
                        "description": f"one row per ({keys})",
                        "sql": f"SELECT {keys}, COUNT(*) AS n FROM {t} GROUP BY {keys} HAVING COUNT(*) > 1"})
        if s.pattern == "scd2":
            vf, vt, cur = s.valid_from, s.valid_to, s.is_current
            out += [
                {"id": f"{bare(t)}_scd2_no_overlap", "table": t, "severity": "error", "expect": "zero_rows",
                 "description": f"no two versions of one ({keys}) overlap in [{vf}, {vt})",
                 "sql": (f"SELECT {', '.join('a.' + k for k in s.keys)}, a.{vf} AS a_from, b.{vf} AS b_from FROM {t} a "
                         f"JOIN {t} b ON {self.km('a', 'b')} AND a.{vf} < b.{vf} AND b.{vf} < a.{vt}")},
                {"id": f"{bare(t)}_scd2_one_current", "table": t, "severity": "error", "expect": "zero_rows",
                 "description": f"at most one current row per ({keys})",
                 "sql": (f"SELECT {keys}, COUNT(*) AS n FROM {t} WHERE {cur} = {self.TRUE} "
                         f"GROUP BY {keys} HAVING COUNT(*) > 1")},
                {"id": f"{bare(t)}_scd2_unique_version", "table": t, "severity": "error", "expect": "zero_rows",
                 "description": f"one version per ({keys}, {vf})",
                 "sql": f"SELECT {keys}, {vf}, COUNT(*) AS n FROM {t} GROUP BY {keys}, {vf} HAVING COUNT(*) > 1"},
                {"id": f"{bare(t)}_scd2_valid_range", "table": t, "severity": "error", "expect": "zero_rows",
                 "description": f"{vt} is after {vf}",
                 "sql": f"SELECT {keys}, {vf}, {vt} FROM {t} WHERE {vt} <= {vf}"},
            ]
        return out


class Sqlite(Ansi):
    """INSERT ... ON CONFLICT dialect; the one the tests execute. Timestamps are ISO text."""
    name = "sqlite"
    TRUE, FALSE = "1", "0"
    text_type, key_type, ts_type, int_type = "TEXT", "TEXT", "TEXT", "INTEGER"
    full_refresh_default = "replace"
    notes = ("sqlite has no MD5, so row_hash__ is the delimited text of the tracked columns (same change detection).",
             "ON CONFLICT needs a UNIQUE/PRIMARY KEY on the target keys.")

    def ne(self, a, b):
        return f"{a} IS NOT {b}"

    def row_hash(self, exprs):
        return " || '|' || ".join(f"COALESCE({self.cast_text(e)}, '~')" for e in exprs)

    def ts_lit(self, v):
        return lit(v)

    def ts_minus(self, e, secs):
        return f"datetime({e}, '-{int(secs)} seconds')"

    def create_stage(self, name, select):
        return [f"DROP TABLE IF EXISTS {name};", f"CREATE TEMP TABLE {name} AS\n{select};"]

    def upsert(self, tgt, rel, cols, keys, compare, guard=None, where=None):
        ref = bare(tgt)
        nonkey = [c for c in cols if c not in keys]
        head = f"INSERT INTO {tgt} ({', '.join(cols)})\nSELECT {', '.join(cols)} FROM {rel} s\nWHERE {where or '1=1'}\n"
        if not nonkey:
            return [head + f"ON CONFLICT ({', '.join(keys)}) DO NOTHING;"]
        conds = [self.changed(ref, "excluded", compare)] + ([guard(ref, "excluded")] if guard else [])
        return [head + f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c in nonkey) + f"\nWHERE {' AND '.join(conds)};"]

    def cdc_apply(self, tgt, stage, cols, guard):
        s, ref = self.s, bare(tgt)
        g = f" AND {guard(ref, 's')}" if guard else ""
        return ([f"DELETE FROM {tgt} WHERE EXISTS (SELECT 1 FROM {stage} s WHERE s.{s.op_col} = {lit(s.delete_value)} "
                 f"AND {self.km(ref, 's')}{g});"]
                + self.upsert(tgt, stage, cols, s.keys, [c for c in cols if c not in s.keys], guard,
                              where=f"s.{s.op_col} <> {lit(s.delete_value)}"))

    def close_current(self, tgt, stage):
        s, ref = self.s, bare(tgt)
        return [f"UPDATE {tgt}\n   SET {s.valid_to} = (SELECT s.{s.effective} FROM {stage} s WHERE {self.km(ref, 's')}),\n"
                f"       {s.is_current} = {self.FALSE}\n WHERE {s.is_current} = {self.TRUE}\n"
                f"   AND EXISTS (SELECT 1 FROM {stage} s WHERE {self.km(ref, 's')} AND s.row_hash__ <> {ref}.{s.hash_col} "
                f"AND s.{s.effective} > {ref}.{s.valid_from});"]


BUILTIN = {"ansi": Ansi, "sqlite": Sqlite}


def dialect_class(name: str):
    if name in BUILTIN:
        return BUILTIN[name]
    if name not in VENDOR_DIALECTS:
        raise SpecError(f"unknown dialect {name!r}; choose from {sorted(BUILTIN) + list(VENDOR_DIALECTS)}")
    path = HERE / name / "dialect.py"
    if not path.exists():
        raise SpecError(f"vendor dialect file missing: {path}")
    spec = importlib.util.spec_from_file_location(f"load_patterns_{name}_dialect", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build(Ansi=Ansi, Sqlite=Sqlite, lit=lit, bare=bare, sibling=sibling, FULL_TABLE_OK=FULL_TABLE_OK)


def load_spec(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SpecError(f"cannot read spec {path}: {e}")


def make(spec_dict: dict, dialect: str = None, run_id: str = None):
    spec = Spec(spec_dict)
    rid = run_id or f"{spec.job}-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    return dialect_class(dialect or spec.dialect)(spec, rid)


def render(spec_dict: dict, dialect: str = None, run_id: str = None) -> str:
    return make(spec_dict, dialect, run_id).render()


def run_sqlite(db_path, spec_dict: dict, run_id: str = None) -> str:
    d = make(spec_dict, "sqlite", run_id)
    script = d.render()
    con = sqlite3.connect(str(db_path))
    try:
        con.executescript(d.ddl(d.s.watermark_table, d.s.audit_table))
        con.executescript(script)
    except sqlite3.Error:
        if con.in_transaction:
            con.rollback()
        raise
    finally:
        con.close()
    return script


def run_checks(db_path, checks: list) -> list:
    con = sqlite3.connect(str(db_path))
    try:
        return [(c["id"], con.execute(c["sql"]).fetchall()) for c in checks]
    finally:
        con.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("render", "ddl", "checks", "run"):
        p = sub.add_parser(name)
        p.add_argument("--spec", required=name != "ddl")
        p.add_argument("--dialect")
        p.add_argument("--run-id")
        p.add_argument("--out")
        p.add_argument("--db", required=name == "run")
        p.add_argument("--apply", action="store_true")
    sub.add_parser("dialects")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "dialects":
            print("\n".join(sorted(BUILTIN) + list(VENDOR_DIALECTS)))
            return 0
        if a.cmd == "ddl":
            sd = load_spec(a.spec) if a.spec else None
            dname = a.dialect or (sd or {}).get("dialect", "ansi")
            cls = dialect_class(dname)
            wm, au = ((sd or {}).get("watermark_table", "load_watermark"), (sd or {}).get("audit_table", "load_audit"))
            print(cls.ddl(wm, au), end="")
            return 0
        sd = load_spec(a.spec)
        if a.cmd == "render":
            text = render(sd, a.dialect, a.run_id)
            if a.out:
                Path(a.out).write_text(text, encoding="utf-8")
                print(f"wrote {a.out}", file=sys.stderr)
            else:
                print(text, end="")
            return 0
        if a.cmd == "checks":
            checks = make(sd, a.dialect or ("sqlite" if a.db else None), a.run_id).checks()
            if not a.db:
                print(json.dumps({"checks": checks}, indent=2))
                return 0
            failed = 0
            for cid, rows in run_checks(a.db, checks):
                print(f"{'FAIL' if rows else 'ok  '}  {cid}  rows={len(rows)}")
                failed += bool(rows)
            return 1 if failed else 0
        if a.cmd == "run":
            if not a.apply:
                print("-- preview only (add --apply to execute against the sqlite file)")
                print(render(sd, "sqlite", a.run_id), end="")
                return 0
            run_sqlite(a.db, sd, a.run_id)
            print(f"applied {Spec(sd).pattern} to {a.db}")
            return 0
    except ValueError as e:  # SpecError, or a dialect refusing an option
        print(f"error: {e}", file=sys.stderr)
        return 2
    except sqlite3.Error as e:
        print(f"sqlite error: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
