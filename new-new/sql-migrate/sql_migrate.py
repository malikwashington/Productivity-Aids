#!/usr/bin/env python3
"""sql_migrate.py - versioned SQL migrations: Flyway-style file names, a checksummed history, an offline CI check.

Answers "which schema changes has this database had, which are still to run, and has anyone edited one
that already ran?". Every migration is a plain .sql file in one folder; the database keeps a history
table recording what ran, when, by whom, and the checksum of exactly what ran. An applied migration
whose file has since changed is drift, not a detail: the next environment would get different SQL.

    checksum = sha256(text-normalised SQL)   comments stripped, whitespace collapsed, trailing ; dropped
                                             (the report-pin `text` mode), so a reformat is not drift.

Files (in --migrations, searched recursively; names must be unique):
    V0001__create_accounts.sql   versioned, runs once, in version order (V1_1 / V1.1 = version 1.1)
    U0001__create_accounts.sql   undo for V0001; REQUIRED when V0001 carries "-- risk: high"
    R__refresh_views.sql         repeatable, re-applied after the versioned ones whenever its checksum changes
    directives (comment lines):  -- risk: high      needs a paired U file
                                 -- split: none     send the file as one statement (triggers, procedures)

Usage:
    python sql_migrate.py verify   --migrations <dir> [--history-json h.json | --target T] [--dialect D]
    python sql_migrate.py plan     --config sql-migrate.json --target dev
    python sql_migrate.py apply    --config sql-migrate.json --target dev [--apply] [--confirm <target>]
    python sql_migrate.py baseline --config sql-migrate.json --target prod --version 4 [--apply]
    python sql_migrate.py mark-applied --config sql-migrate.json --target dev --version 4 [--apply]
    python sql_migrate.py repair   --config sql-migrate.json --target dev --by <name> --reason "<why>" [--apply]
    (--sqlite <file.db> is a shortcut target for the built-in sqlite3 adapter)

Inputs:
    --config        targets, history table and migrations folder (copy sql-migrate.example.json).
                    Connection values are "env:NAME" references, never literal secrets.
    --target        a target from the config. adapter: sqlite | dbapi (any DB-API driver, imported
                    lazily) | cli (psql / sqlcmd / snowsql / dbsqlcli via an argv template; history
                    is read from a JSON export of the history table, the "ledger").
    --history-json  history rows as JSON (a list, or {"history": [...]}) for an offline verify / plan.
    --dialect       sqlite | postgres | redshift | snowflake | databricks | sqlserver: picks the
                    vendor folder's history DDL, CLI template and transactional-DDL behaviour.

Outputs (stdout): one line per finding / pending migration / applied migration.
    verify  ERROR lines for: duplicate version, version gap, risk: high without undo, applied
            migration whose checksum changed, applied migration whose file is missing, pending
            migration older than the latest applied (out of order), failed migration in history.
            WARN lines for: unrecognised .sql names, undo without a migration, non-idempotent DDL
            on engines without transactional DDL.
    apply   previews unless --apply. A protected target also needs --confirm <target name>.
            Each migration and its history row commit together where the engine allows it.

Exit codes: 0 clean / nothing to do / preview, 1 verify findings or a migration failed, 2 bad input,
            3 a migration was applied (or partly applied) but its history row could not be written
            (state needs repair; `mark-applied` records a fully applied one).
Requires: nothing for sqlite and cli; the target's DB-API driver for adapter dbapi.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = re.compile(r"\s+")
V_RE = re.compile(r"^([VU])(\d+(?:[._]\d+)*)__(.+)\.sql$", re.I)
R_RE = re.compile(r"^R__(.+)\.sql$", re.I)
RISK_RE = re.compile(r"^\s*--\s*risk\s*:\s*(\w+)", re.I | re.M)
SPLIT_RE = re.compile(r"^\s*--\s*split\s*:\s*none\b", re.I | re.M)
DOLLAR_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,2}$")
COLUMNS = ["installed_rank", "version", "description", "type", "script", "checksum",
           "applied_by", "applied_at", "execution_ms", "success", "note"]
OK, FAILED, CLEARED = 1, 0, 2     # history.success values; CLEARED = failed, then cleared by repair
SQLITE_HISTORY = (
    "CREATE TABLE IF NOT EXISTS {table} (installed_rank INTEGER PRIMARY KEY, version TEXT, "
    "description TEXT NOT NULL, type TEXT NOT NULL, script TEXT NOT NULL, checksum TEXT, "
    "applied_by TEXT NOT NULL, applied_at TEXT NOT NULL, execution_ms INTEGER, "
    "success INTEGER NOT NULL, note TEXT)")
BLOCKING = ("duplicate", "gap", "risk_no_undo", "changed", "missing_file", "failed", "out_of_order")


class BadInput(Exception):
    """Bad config or input: exit 2, fail closed."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- normalisation (copied from report-pin)
def strip_comments(sql: str) -> str:
    """Remove -- and /* */ comments without touching comment-like text inside string literals."""
    out, i, n = [], 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "\\" and quote == "'" and i + 1 < n:
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append("\n")
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def canonical(sql: str) -> str:
    return WS.sub(" ", strip_comments(sql)).strip().rstrip(";").strip()


def checksum(sql: str) -> str:
    return hashlib.sha256(canonical(sql).encode("utf-8")).hexdigest()


def split_statements(sql: str, dialect: str = "sqlite") -> list:
    """Split on ; outside literals, comments and $$ bodies; sqlserver also splits on GO lines."""
    chunks = re.split(r"(?im)^\s*GO\s*;?\s*$", sql) if dialect == "sqlserver" else [sql]
    out = []
    for chunk in chunks:
        buf, i, n = [], 0, len(chunk)
        while i < n:
            ch = chunk[i]
            if ch in ("'", '"', "`"):
                j = i + 1
                while j < n:
                    if chunk[j] == ch:
                        if j + 1 < n and chunk[j + 1] == ch:
                            j += 2
                            continue
                        break
                    j += 1
                buf.append(chunk[i:j + 1])
                i = j + 1
                continue
            if ch == "$":
                m = DOLLAR_RE.match(chunk, i)
                if m:
                    end = chunk.find(m.group(0), m.end())
                    end = n if end == -1 else end + len(m.group(0))
                    buf.append(chunk[i:end])
                    i = end
                    continue
            if chunk.startswith("--", i) or chunk.startswith("/*", i):
                if chunk.startswith("--", i):
                    end = chunk.find("\n", i)
                    end = n if end == -1 else end
                else:
                    end = chunk.find("*/", i + 2)
                    end = n if end == -1 else end + 2
                buf.append(chunk[i:end])
                i = end
                continue
            if ch == ";":
                out.append("".join(buf))
                buf = []
                i += 1
                continue
            buf.append(ch)
            i += 1
        out.append("".join(buf))
    return [s.strip() for s in out if strip_comments(s).strip()]


# ---------------------------------------------------------------- migration files
class Migration:
    def __init__(self, kind, path: Path, version=None, description=""):
        self.kind, self.path, self.version = kind, path, version
        self.script = path.name
        self.description = description.replace("_", " ")
        self.text = path.read_text(encoding="utf-8-sig", errors="replace")
        self.checksum = checksum(self.text)
        risk = RISK_RE.search(self.text)
        self.risk = risk.group(1).lower() if risk else ""
        self.split_none = bool(SPLIT_RE.search(self.text))

    @property
    def vstr(self) -> str:
        return ".".join(str(x) for x in self.version) if self.version else ""

    def label(self) -> str:
        return (f"V{self.vstr}" if self.kind == "V" else self.kind) + f"  {self.description}"


def parse_version(text: str) -> tuple:
    return tuple(int(x) for x in re.split(r"[._]", str(text)) if x != "")


def cli_version(text) -> tuple:
    """parse_version for a --version argument: bad input exits 2 instead of a traceback."""
    try:
        v = parse_version(text)
    except ValueError:
        v = ()
    if not v:
        raise BadInput(f"--version {text!r} is not a version number (use digits separated by . or _).")
    return v


def discover(folder: Path) -> dict:
    if not folder.is_dir():
        raise BadInput(f"migrations folder {folder} not found.")
    found = {"V": [], "U": [], "R": [], "unrecognised": [], "names": {}}
    for path in sorted(folder.rglob("*.sql")):
        if path.name.lower() in found["names"]:
            raise BadInput(f"script name {path.name} appears twice: {found['names'][path.name.lower()]} and {path}")
        found["names"][path.name.lower()] = path
        m, r = V_RE.match(path.name), R_RE.match(path.name)
        if m:
            found[m.group(1).upper()].append(Migration(m.group(1).upper(), path, parse_version(m.group(2)), m.group(3)))
        elif r:
            found["R"].append(Migration("R", path, None, r.group(1)))
        else:
            found["unrecognised"].append(path.name)
    found["V"].sort(key=lambda x: x.version)
    found["R"].sort(key=lambda x: x.script.lower())
    return found


# ---------------------------------------------------------------- history analysis
def norm_row(row: dict) -> dict:
    out = {c: row.get(c) for c in COLUMNS}
    s = str(out["success"]).strip().lower()
    out["success"] = OK if s in ("1", "true", "t", "yes") else CLEARED if s == "2" else FAILED
    out["version"] = "" if out["version"] in (None, "") else ".".join(str(x) for x in parse_version(out["version"]))
    out["type"] = str(out["type"] or "").upper()
    out["installed_rank"] = int(out["installed_rank"] or 0)
    return out


def load_history_json(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise BadInput(f"history file {path} could not be read ({e}).")
    except ValueError as e:
        raise BadInput(f"history file {path} is not valid JSON ({e}).")
    rows = data.get("history") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise BadInput(f"history file {path} must be a list of rows or {{\"history\": [...]}}.")
    for r in rows:
        if not isinstance(r, dict) or "type" not in r or "script" not in r:
            raise BadInput(f"history file {path}: every row needs at least type and script.")
    return [norm_row(r) for r in rows]


def analyse(files: dict, history, dialect: str, vendor: dict) -> dict:
    res = {k: [] for k in BLOCKING + ("pending", "repeat_pending", "below_baseline", "warn")}
    versions = {}
    for m in files["V"]:
        if m.version in versions:
            res["duplicate"].append(f"version {m.vstr}: {versions[m.version].script} and {m.script}")
        versions.setdefault(m.version, m)
    undo = {m.version: m for m in files["U"]}
    for m in files["V"]:
        if m.risk == "high" and m.version not in undo:
            res["risk_no_undo"].append(f"{m.script} is '-- risk: high' but has no U{m.vstr}__*.sql undo script")
    for v, u in undo.items():
        if v not in versions:
            res["warn"].append(f"undo {u.script} has no matching V migration")
    for name in files["unrecognised"]:
        res["warn"].append(f"{name} does not match V<n>__name.sql, U<n>__name.sql or R__name.sql; ignored")
    if not vendor.get("transactional_ddl", True):
        for m in files["V"] + files["R"]:
            for stmt in split_statements(strip_comments(m.text), dialect):
                head = WS.sub(" ", stmt).strip().upper()
                padded = f" {head} "
                if head.startswith("CREATE ") and " IF NOT EXISTS " not in padded and " OR REPLACE " not in padded:
                    res["warn"].append(f"{m.script}: '{head[:60]}' has no IF NOT EXISTS / OR REPLACE guard; "
                                       f"{dialect} cannot roll back a partial run")
                if head.startswith("DROP ") and " IF EXISTS " not in padded:
                    res["warn"].append(f"{m.script}: '{head[:60]}' has no IF EXISTS guard")

    rows = history or []
    applied, baseline = {}, None
    for r in sorted(rows, key=lambda x: x["installed_rank"]):
        if r["success"] == FAILED and r["type"] in ("V", "R"):
            res["failed"].append(f"{r['script']} failed at {r['applied_at']} ({r['note'] or 'no note'}); "
                                 f"fix it, then run repair")
        if r["success"] != OK:
            continue
        if r["type"] == "B" and r["version"]:
            baseline = max(baseline or (), parse_version(r["version"]))
        elif r["type"] == "V" and r["version"]:
            applied[parse_version(r["version"])] = r
    latest = max(list(applied) + ([baseline] if baseline else []), default=None)
    for m in files["V"]:
        row = applied.get(m.version)
        if row is not None:
            if row["checksum"] and row["checksum"] != m.checksum:
                res["changed"].append(f"{m.script} ran with checksum {row['checksum'][:12]}, file is now "
                                      f"{m.checksum[:12]}; restore the file or run repair")
        elif baseline and m.version <= baseline:
            res["below_baseline"].append(m)
        else:
            if latest and m.version < latest:
                res["out_of_order"].append(f"{m.script} is pending but older than applied V"
                                           f"{'.'.join(str(x) for x in latest)}")
            res["pending"].append(m)
    on_disk = {m.version for m in files["V"]}
    for v, row in applied.items():
        if v not in on_disk:
            res["missing_file"].append(f"V{row['version']} ({row['script']}) is applied but its file is missing")
    majors = sorted({v[0] for v in on_disk} | ({baseline[0]} if baseline else set()))
    if majors:
        res["gap"] = [f"no migration for version {x}" for x in range(majors[0], majors[-1] + 1) if x not in majors]
    last_r = {}
    for r in sorted(rows, key=lambda x: x["installed_rank"]):
        if r["type"] == "R" and r["success"] == OK:
            last_r[r["script"].lower()] = r["checksum"]
    res["repeat_pending"] = [m for m in files["R"] if last_r.get(m.script.lower()) != m.checksum]
    return res


# ---------------------------------------------------------------- config / targets
def resolve(value):
    """Config values: literal, or "env:NAME" read from the environment. Never printed."""
    if isinstance(value, str) and value.startswith("env:"):
        name = value[4:]
        if name not in os.environ:
            raise BadInput(f"environment variable {name} is not set.")
        return os.environ[name]
    if isinstance(value, str) and value.startswith("secret://"):
        raise BadInput("secret:// references need your secret resolver; export the value to an env var "
                       "and reference it as env:NAME.")
    return value


def load_vendor(dialect: str) -> dict:
    if dialect == "sqlite":
        return {"transactional_ddl": True, "history_ddl": SQLITE_HISTORY}
    folder = HERE / dialect
    if not (folder / "cli.json").is_file():
        known = sorted(p.parent.name for p in HERE.glob("*/cli.json"))
        raise BadInput(f"unknown dialect {dialect}; use sqlite or one of: {', '.join(known)}")
    info = json.loads((folder / "cli.json").read_text(encoding="utf-8"))
    info["history_ddl"] = (folder / "history.sql").read_text(encoding="utf-8")
    return info


def literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def insert_sql(table: str, row: dict) -> str:
    return (f"INSERT INTO {table} ({', '.join(COLUMNS)}) VALUES "
            f"({', '.join(literal(row[c]) for c in COLUMNS)})")


def update_sql(table: str, rank: int, fields: dict) -> str:
    sets = ", ".join(f"{k} = {literal(v)}" for k, v in fields.items())
    return f"UPDATE {table} SET {sets} WHERE installed_rank = {int(rank)}"


class DbapiAdapter:
    """Any DB-API 2.0 connection. Transactional engines commit a migration with its history row."""

    def __init__(self, conn, paramstyle, table, dialect, vendor):
        self.conn, self.paramstyle, self.table, self.dialect, self.vendor = conn, paramstyle, table, dialect, vendor
        self.transactional = vendor.get("transactional_ddl", True)
        self.exists = False

    def begin(self):
        pass

    def _exec_params(self, cur, sql_with_marks: str, values: list):
        style = self.paramstyle
        if style == "qmark":
            cur.execute(sql_with_marks, values)
        elif style in ("format", "pyformat"):
            cur.execute(sql_with_marks.replace("?", "%s"), values)
        elif style == "numeric":
            parts = sql_with_marks.split("?")
            cur.execute("".join(p + (f":{i + 1}" if i < len(parts) - 1 else "") for i, p in enumerate(parts)), values)
        else:   # named
            parts = sql_with_marks.split("?")
            cur.execute("".join(p + (f":p{i}" if i < len(parts) - 1 else "") for i, p in enumerate(parts)),
                        {f"p{i}": v for i, v in enumerate(values)})

    def read_history(self) -> list:
        cur = self.conn.cursor()
        try:
            cur.execute(f"SELECT {', '.join(COLUMNS)} FROM {self.table}")
            rows = [dict(zip(COLUMNS, r)) for r in cur.fetchall()]
            self.exists = True
        except Exception:   # history table not there yet
            rows = []
        try:
            self.conn.rollback()
        except Exception:
            pass
        return [norm_row(r) for r in rows]

    def ensure_history(self):
        if self.exists:
            return
        cur = self.conn.cursor()
        for stmt in split_statements(self.vendor["history_ddl"].replace("{table}", self.table), self.dialect):
            cur.execute(stmt)
        self.conn.commit()
        self.exists = True

    def _insert(self, cur, row):
        self._exec_params(cur, f"INSERT INTO {self.table} ({', '.join(COLUMNS)}) VALUES "
                               f"({', '.join('?' for _ in COLUMNS)})", [row[c] for c in COLUMNS])

    def apply(self, m: Migration, row: dict):
        """Run one migration. Returns (ok, message, state). state is "" when ok, else one of:
        "failed" (statement failed, nothing needs repair), "history_failed" (history insert failed and
        the migration rolled back), "unrecorded" (all statements committed, no history row),
        "partial" (some statements committed, no history row)."""
        stmts = [m.text] if m.split_none else split_statements(m.text, self.dialect)
        done, t0 = 0, time.time()
        try:
            if self.transactional:
                self.begin()
            cur = self.conn.cursor()
            for stmt in stmts:
                cur.execute(stmt)
                done += 1
                if not self.transactional:
                    self.conn.commit()
        except Exception as e:
            self._rollback()
            msg = f"statement {done + 1} of {len(stmts)}: {type(e).__name__}: {str(e)[:300]}"
            committed = not self.transactional and done
            if committed:
                msg += f" ({done} statement(s) already committed; {self.dialect} cannot roll back DDL)"
            row.update(success=FAILED, note=f"failed: {msg}", execution_ms=int((time.time() - t0) * 1000))
            if not self._write_failed_row(row) and committed:
                return False, msg + "; no history row exists for it", "partial"
            return False, msg, "failed"
        row["execution_ms"] = int((time.time() - t0) * 1000)
        try:
            self._insert(cur, row)
            self.conn.commit()
        except Exception as e:
            self._rollback()
            msg = f"history write failed: {type(e).__name__}: {str(e)[:300]}"
            if self.transactional:
                return False, msg + " (the migration was rolled back)", "history_failed"
            return False, msg + f" ({len(stmts)} statement(s) already committed)", "unrecorded"
        return True, "", ""

    def _rollback(self):
        try:
            self.conn.rollback()
        except Exception:
            pass

    def _write_failed_row(self, row: dict) -> bool:
        try:
            self.begin()
            self._insert(self.conn.cursor(), row)
            self.conn.commit()
            return True
        except Exception:
            self._rollback()
            return False

    def record(self, row: dict):
        self.ensure_history()
        self.begin()
        self._insert(self.conn.cursor(), row)
        self.conn.commit()

    def update(self, rank: int, fields: dict):
        self.begin()
        names = list(fields)
        self._exec_params(self.conn.cursor(), f"UPDATE {self.table} SET {', '.join(n + ' = ?' for n in names)} "
                                              f"WHERE installed_rank = ?", [fields[n] for n in names] + [rank])
        self.conn.commit()

    def close(self):
        self.conn.close()


class SqliteAdapter(DbapiAdapter):
    """Built-in reference adapter. Autocommit off at the driver; explicit BEGIN so DDL is transactional too."""

    def __init__(self, path, table):
        super().__init__(sqlite3.connect(str(path), isolation_level=None), "qmark", table, "sqlite",
                         load_vendor("sqlite"))

    def begin(self):
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN")


class CliAdapter:
    """Shell out to the engine's approved CLI with an argv template. History is read from a JSON ledger
    (an export of the history table); every write goes to the database AND the ledger."""

    def __init__(self, target, table, dialect, vendor, ledger: Path):
        self.table, self.dialect, self.vendor, self.ledger = table, dialect, vendor, ledger
        self.argv = target.get("argv") or vendor.get("argv")
        if not self.argv:
            raise BadInput("cli target needs an argv template (target.argv or the vendor cli.json).")
        self.wrap = target.get("wrap", vendor.get("wrap")) or ["", ""]
        self.vars = target.get("vars") or {}
        self.transactional = vendor.get("transactional_ddl", True)

    def read_history(self) -> list:
        if not self.ledger or not self.ledger.is_file():
            raise BadInput(f"cli target needs its history ledger {self.ledger}: export the history table to "
                           f"JSON, or write [] for a database that has never been migrated.")
        return load_history_json(self.ledger)

    def _run(self, sql_text: str):
        tmp = tempfile.mkdtemp(prefix="sql_migrate_")
        path = Path(tmp) / "script.sql"
        path.write_text(sql_text, encoding="utf-8")
        values = {k: resolve(v) for k, v in self.vars.items()}
        values["file"] = str(path)
        try:
            argv = [str(a).format_map(values) for a in self.argv]
        except KeyError as e:
            raise BadInput(f"argv template uses {{{e.args[0]}}} but the target has no var of that name.")
        try:
            proc = subprocess.run(argv, capture_output=True, text=True)
        except OSError as e:
            return False, f"could not start {argv[0]}: {e}"
        finally:
            try:
                path.unlink()
                os.rmdir(tmp)
            except OSError:
                pass
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            return False, f"exit {proc.returncode}: " + " | ".join(t[:200] for t in tail)
        return True, ""

    def _append_ledger(self, row):
        rows = load_history_json(self.ledger)
        rows.append(dict(row))
        self.ledger.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")

    @staticmethod
    def _terminated(text: str) -> str:
        text = text.rstrip()
        return text if strip_comments(text).rstrip().endswith(";") else text + "\n;"

    def ensure_history(self):
        ok, err = self._run(self.vendor["history_ddl"].replace("{table}", self.table))
        if not ok:
            raise BadInput(f"could not create history table {self.table}: {err}")

    def apply(self, m: Migration, row: dict):
        """Same contract as DbapiAdapter.apply. Without transactional DDL the statements and the
        history insert run as two scripts, so "applied, history failed" is told apart from "failed"."""
        t0 = time.time()
        insert = self._terminated(insert_sql(self.table, row)) + "\n"
        if self.transactional:
            body = "\n".join(x for x in (self.wrap[0], self._terminated(m.text),
                                         self._terminated(insert_sql(self.table, row)), self.wrap[1]) if x)
            ok, err = self._run(body + "\n")
        else:
            ok, err = self._run(self._terminated(m.text) + "\n")
        row["execution_ms"] = int((time.time() - t0) * 1000)
        if not ok:
            row.update(success=FAILED, note=f"failed: {err}")
            # the ledger mirrors the history table: add the failed row only if the database took it
            if self._run(self._terminated(insert_sql(self.table, row)) + "\n")[0]:
                self._append_ledger(row)
                return False, err, "failed"
            if not self.transactional:
                return (False, err + "; some statements may be committed and no history row exists for it",
                        "partial")
            return False, err + "; no history row was written for the failure", "failed"
        if not self.transactional:
            ok, err = self._run(insert)
            if not ok:
                return False, f"history write failed: {err} (the statements ran)", "unrecorded"
        # transactional: migration and history insert ran as one script, so success means the row is written
        self._append_ledger(row)
        return True, "", ""

    def record(self, row):
        self.ensure_history()
        ok, err = self._run(self._terminated(insert_sql(self.table, row)) + "\n")
        if not ok:
            raise BadInput(f"could not record history: {err}")
        self._append_ledger(row)

    def update(self, rank, fields):
        ok, err = self._run(self._terminated(update_sql(self.table, rank, fields)) + "\n")
        if not ok:
            raise BadInput(f"could not update history: {err}")
        rows = load_history_json(self.ledger)
        for r in rows:
            if r["installed_rank"] == rank:
                r.update(fields)
        self.ledger.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")

    def close(self):
        pass


def build_adapter(target: dict, table: str, dialect: str, vendor: dict, base: Path, ledger_arg):
    kind = target.get("adapter", "sqlite")
    if kind == "sqlite":
        if not target.get("database"):
            raise BadInput("sqlite target needs \"database\".")
        return SqliteAdapter(base / str(resolve(target["database"])), table)
    if kind == "dbapi":
        driver = target.get("driver")
        if not driver:
            raise BadInput("dbapi target needs \"driver\" (the DB-API module name).")
        try:
            mod = importlib.import_module(driver)
        except ImportError:
            raise BadInput(f"DB-API driver {driver} is not installed; install it or use adapter cli.")
        kwargs = {k: resolve(v) for k, v in (target.get("connect") or {}).items()}
        conn = mod.connect(**kwargs)
        return DbapiAdapter(conn, target.get("paramstyle") or getattr(mod, "paramstyle", "qmark"), table, dialect, vendor)
    if kind == "cli":
        ledger = ledger_arg or (base / target["history_json"] if target.get("history_json") else None)
        return CliAdapter(target, table, dialect, vendor, Path(ledger) if ledger else None)
    raise BadInput(f"unknown adapter {kind}; use sqlite | dbapi | cli.")


# ---------------------------------------------------------------- commands
def print_findings(res: dict) -> int:
    errors = 0
    for key in BLOCKING:
        for msg in res[key]:
            print(f"ERROR  {key:13s} {msg}")
            errors += 1
    for msg in res["warn"]:
        print(f"WARN   {msg}")
    return errors


def print_pending(res: dict):
    for m in res["pending"]:
        extra = "  (risk: high, undo present)" if m.risk == "high" else ""
        print(f"PENDING   {m.label()}  [{m.script}]{extra}")
    for m in res["repeat_pending"]:
        print(f"PENDING   R  {m.description}  [{m.script}]  (repeatable, new or changed)")
    for m in res["below_baseline"]:
        print(f"SKIPPED   {m.label()}  (at or below baseline)")
    if not res["pending"] and not res["repeat_pending"]:
        print("Nothing pending.")


def new_row(rank, m: Migration, by: str) -> dict:
    return {"installed_rank": rank, "version": m.vstr or None, "description": m.description, "type": m.kind,
            "script": m.script, "checksum": m.checksum, "applied_by": by, "applied_at": now(),
            "execution_ms": 0, "success": OK, "note": ""}


def cmd_apply(a, res, history, adapter, target_name, target) -> int:
    blocking = [k for k in BLOCKING if res[k] and not (k == "out_of_order" and a.out_of_order)]
    if blocking:
        print_findings(res)
        print(f"REFUSED: fix {', '.join(blocking)} first (see sql_migrate.py verify).")
        return 1
    print_pending(res)
    todo = res["pending"] + res["repeat_pending"]
    if not todo:
        return 0
    if not a.apply:
        print(f"PREVIEW: {len(todo)} migration(s) would run on {target_name}. Re-run with --apply.")
        return 0
    if target.get("protected") and a.confirm != target_name:
        raise BadInput(f"target {target_name} is protected; add --confirm {target_name}.")
    adapter.ensure_history()
    rank = max((r["installed_rank"] for r in history), default=0)
    for m in todo:
        rank += 1
        row = new_row(rank, m, a.by)
        ok, err, state = adapter.apply(m, row)
        if state == "unrecorded" and not row["version"]:
            print(f"APPLIED BUT UNRECORDED: {m.script} - check the schema, then apply again "
                  f"(the repeatable will be re-run)")
            print(f"  {m.label()}: {err}")
            print("STOPPED: later migrations were not run.")
            return 3
        if state == "unrecorded":
            print(f"APPLIED BUT UNRECORDED: {row['version']} - run 'sql_migrate.py mark-applied --version "
                  f"{row['version']} --apply' after checking the schema")
            print(f"  {m.label()}: {err}")
            print("STOPPED: later migrations were not run.")
            return 3
        if state == "partial":
            print(f"PARTLY APPLIED, NO HISTORY ROW: {row['version']} - check the schema and repair it by hand "
                  f"before applying again; applying again would re-run committed statements")
            print(f"  {m.label()}: {err}")
            print("STOPPED: later migrations were not run.")
            return 3
        if not ok:
            print(f"FAILED    {m.label()}: {err}")
            if state == "history_failed":
                print("STOPPED: nothing was applied. Fix the history table problem, then apply again.")
            else:
                print("STOPPED: later migrations were not run. Fix the file, then run repair and apply again.")
            return 1
        print(f"APPLIED   {m.label()}  ({row['execution_ms']} ms)")
    return 0


def cmd_baseline(a, history, adapter, target_name, target) -> int:
    if not a.version:
        raise BadInput("baseline needs --version <n>.")
    if any(r["success"] == OK and r["type"] in ("V", "B") for r in history):
        raise BadInput("history already has applied migrations or a baseline; baseline is for a fresh history.")
    vstr = ".".join(str(x) for x in cli_version(a.version))
    print(f"BASELINE  V{vstr} on {target_name}: migrations at or below it are treated as applied.")
    if not a.apply:
        print("PREVIEW: re-run with --apply to record it.")
        return 0
    if target.get("protected") and a.confirm != target_name:
        raise BadInput(f"target {target_name} is protected; add --confirm {target_name}.")
    rank = max((r["installed_rank"] for r in history), default=0) + 1
    adapter.record({"installed_rank": rank, "version": vstr, "description": "<< baseline >>", "type": "B",
                    "script": "<< baseline >>", "checksum": "", "applied_by": a.by, "applied_at": now(),
                    "execution_ms": 0, "success": OK, "note": a.reason or ""})
    print("RECORDED baseline.")
    return 0


def cmd_mark_applied(a, files, history, adapter, target_name, target) -> int:
    if not a.version:
        raise BadInput("mark-applied needs --version <n>.")
    vtuple = cli_version(a.version)
    m = next((x for x in files["V"] if x.version == vtuple), None)
    if m is None:
        raise BadInput(f"mark-applied: no versioned migration file for version {a.version}.")
    if any(r["success"] == OK and r["type"] == "V" and r["version"] and parse_version(r["version"]) == vtuple
           for r in history):
        raise BadInput(f"mark-applied: V{m.vstr} already has an applied history row.")
    print(f"MARK-APPLIED  {m.label()}  [{m.script}] on {target_name}: records it as applied without running it.")
    if not a.apply:
        print("PREVIEW: check the schema, then re-run with --apply to record it.")
        return 0
    if target.get("protected") and a.confirm != target_name:
        raise BadInput(f"target {target_name} is protected; add --confirm {target_name}.")
    rank = max((r["installed_rank"] for r in history), default=0) + 1
    row = new_row(rank, m, a.by)
    row["note"] = f"marked applied by {a.by} at {now()}" + (f": {a.reason}" if a.reason else "")
    adapter.record(row)
    print(f"RECORDED  {m.label()}")
    return 0


def cmd_repair(a, files, history, adapter, target_name, target) -> int:
    if not a.reason or not a.by_given:
        raise BadInput("repair needs --by <name> and --reason \"<why>\": a repair is an attributed act.")
    by_version = {m.version: m for m in files["V"]}
    fixes = []
    for r in history:
        if r["success"] == FAILED and r["type"] in ("V", "R"):
            fixes.append((r, {"success": CLEARED, "note": f"{r['note'] or ''} | cleared by {a.by} at {now()}: {a.reason}"[:2000]},
                          f"CLEAR     failed {r['script']}"))
        elif r["success"] == OK and r["type"] == "V" and r["version"]:
            m = by_version.get(parse_version(r["version"]))
            if m and r["checksum"] and r["checksum"] != m.checksum:
                note = (f"{r['note'] or ''} | checksum {r['checksum'][:12]} -> {m.checksum[:12]} repaired by "
                        f"{a.by} at {now()}: {a.reason}").lstrip(" |")
                fixes.append((r, {"checksum": m.checksum, "note": note[:2000]},
                              f"RECHECKSUM {r['script']} {r['checksum'][:12]} -> {m.checksum[:12]}"))
    if not fixes:
        print("Nothing to repair.")
        return 0
    for _, _, line in fixes:
        print(line)
    if not a.apply:
        print(f"PREVIEW: {len(fixes)} history row(s) would change. Re-run with --apply.")
        return 0
    if target.get("protected") and a.confirm != target_name:
        raise BadInput(f"target {target_name} is protected; add --confirm {target_name}.")
    for row, fields, _ in fixes:
        adapter.update(row["installed_rank"], fields)
    print(f"REPAIRED {len(fixes)} history row(s).")
    return 0


def run(a) -> int:
    cfg, base = {}, Path.cwd()
    if a.config:
        try:
            cfg = json.loads(Path(a.config).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            raise BadInput(f"config {a.config} could not be read ({e}).")
        base = Path(a.config).resolve().parent
    migrations = Path(a.migrations) if a.migrations else base / cfg.get("migrations_dir", "migrations")
    table = a.history_table or cfg.get("history_table", "schema_history")
    if not IDENT_RE.match(table):
        raise BadInput(f"history table {table!r} is not a plain [catalog.][schema.]name identifier.")
    target_name, target = None, {}
    if a.sqlite:
        target_name, target = "sqlite", {"adapter": "sqlite", "database": str(Path(a.sqlite).resolve())}
    elif a.target:
        targets = cfg.get("targets") or {}
        if a.target not in targets:
            raise BadInput(f"target {a.target} is not in the config (have: {', '.join(targets) or 'none'}).")
        target_name, target = a.target, targets[a.target]
    dialect = a.dialect or target.get("dialect") or ("sqlite" if target.get("adapter", "sqlite") == "sqlite" else None)
    if not dialect:
        raise BadInput("set \"dialect\" on the target or pass --dialect.")
    vendor = load_vendor(dialect)
    files = discover(migrations)
    a.by_given = bool(a.by)
    a.by = a.by or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"

    adapter, history = None, None
    if target_name and (a.command != "verify" or not a.history_json):
        adapter = build_adapter(target, table, dialect, vendor, base, a.history_json)
    try:
        if a.history_json and not isinstance(adapter, CliAdapter):
            history = load_history_json(Path(a.history_json))
        elif adapter is not None:
            history = adapter.read_history()
        res = analyse(files, history, dialect, vendor)
        print(f"{len(files['V'])} versioned, {len(files['R'])} repeatable, {len(files['U'])} undo in {migrations}"
              + (f"; target {target_name} ({dialect})" if target_name else ""))
        if a.command == "verify":
            if history is None:
                print("NOTE   no history given (--history-json or --target): checksum and order checks skipped")
            errors = print_findings(res)
            print(f"RESULT: {errors} error(s), {len(res['warn'])} warning(s)")
            return 1 if errors else 0
        if a.command == "plan":
            errors = print_findings(res)
            print_pending(res)
            if errors:
                print("NOTE   apply will refuse until the errors above are fixed.")
            return 0
        if adapter is None:
            raise BadInput(f"{a.command} needs a --target (or --sqlite).")
        if a.command == "apply":
            return cmd_apply(a, res, history or [], adapter, target_name, target)
        if a.command == "baseline":
            return cmd_baseline(a, history or [], adapter, target_name, target)
        if a.command == "mark-applied":
            return cmd_mark_applied(a, files, history or [], adapter, target_name, target)
        return cmd_repair(a, files, history or [], adapter, target_name, target)
    finally:
        if adapter is not None:
            adapter.close()


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="sql-migrate.json (targets, history_table, migrations_dir)")
    common.add_argument("--migrations", help="migrations folder (overrides the config)")
    common.add_argument("--target", help="target name from the config")
    common.add_argument("--sqlite", help="shortcut: a sqlite database file as the target")
    common.add_argument("--dialect", help="sqlite | postgres | redshift | snowflake | databricks | sqlserver")
    common.add_argument("--history-table", help="history table name (default schema_history)")
    common.add_argument("--history-json", help="history rows as JSON (offline verify/plan; ledger for cli targets)")
    common.add_argument("--apply", action="store_true", help="actually write (default is a preview)")
    common.add_argument("--confirm", help="the target name, required to write to a protected target")
    common.add_argument("--by", help="who is applying / repairing (default: the OS user)")
    common.add_argument("--reason", help="why (repair: required; baseline: recorded as the note)")
    common.add_argument("--version", help="baseline / mark-applied version")
    common.add_argument("--out-of-order", action="store_true", help="apply: allow pending migrations older than applied")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("plan", "verify", "apply", "baseline", "mark-applied", "repair"):
        sub.add_parser(name, parents=[common])
    a = ap.parse_args(argv)
    try:
        return run(a)
    except BadInput as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
