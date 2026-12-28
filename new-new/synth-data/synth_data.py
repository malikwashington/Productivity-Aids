#!/usr/bin/env python3
"""synth_data.py - seeded, deterministic, FK-consistent fake data from a schema spec.

Answers "how do I get realistic-shaped data for a demo, a test or a pipeline dry-run without
touching a single real record?": every value comes from a seeded generator, so the same spec and
seed give byte-identical files on any machine. Foreign keys only point at rows that exist, and with
`tenants` set every tenant-scoped table is generated per tenant, and FKs never cross a tenant, so
access-policy and row-level-security tests have isolated tenants to prove against.

Usage:
    python synth_data.py generate --spec spec.json --format csv|sql|sqlite --out <dir|file>
                                  [--seed N] [--dialect ansi|postgres|redshift|snowflake|databricks|mysql|sqlserver|sqlite]
                                  [--ddl]
    python synth_data.py derive   [--columns columns.csv] [--profile profile.json] [--rows 100]
                                  [--tenants N] [--seed 42] --out spec.json
    python synth_data.py validate --spec spec.json

Inputs:
    --spec      schema spec JSON (see synth-data.example.json):
                {"seed": 42, "tenants": {"count": 2, "column": "tenant_key"},
                 "tables": [{"name": "customer", "rows": 10, "tenant_scoped": true,
                             "columns": [{"name": "id", "type": "int", "generator": "sequence",
                                          "unique": true, "null_rate": 0, "fk": "other.col"}]}]}
                generators: sequence, choice (values, weights), int_range, float_range (decimals),
                zipf (values, s), date_range / timestamp_range (start, end), uuid, pattern
                (regex-lite: literals, \\d \\w \\l \\u, [a-z0-9], {n} {n,m} ?), email, phone,
                name / first_name / last_name, lorem (words [min,max]), constant, bool, fk
    --columns   catalog-harvest columns.csv to derive a starting spec from (types and nullability)
    --profile   data_profile.py output JSON; per-column null_pct, min/max and top_values override
                the derived defaults. With no --columns, the tables and types come from it.

Outputs:
    csv     <out>/<table>.csv, "\\n" line endings, empty cell = NULL
    sql     one file of INSERT statements (dialect-quoted identifiers), optional CREATE TABLE
    sqlite  a sqlite database file with typed tables (replaced if it exists)

Exit codes: 0 ok, 2 bad spec (unknown generator or FK, FK cycle, unique values exhausted).
Standard library only. Never uses the global random module: every column has its own
random.Random seeded from sha256(seed, table, column), so adding a column does not shift the others.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import re
import sqlite3
import sys
import uuid
from pathlib import Path
from random import Random

FIRST = ["Testy", "Sample", "Demo", "Fixture", "Mock", "Stub", "Dummy", "Placeholder", "Example", "Synthetic"]
LAST = ["McTest", "Datapoint", "Recordson", "Fakerly", "Rowe", "Columnar", "Nullman", "Keyes", "Queryton", "Fixtureby"]
LOREM = ("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore "
         "et dolore magna aliqua ut enim ad minim veniam quis nostrud exercitation ullamco").split()
GENERATORS = {"sequence", "choice", "int_range", "float_range", "zipf", "date_range", "timestamp_range", "uuid",
              "pattern", "email", "phone", "name", "first_name", "last_name", "lorem", "constant", "bool", "fk"}
TYPES = {"int", "float", "text", "date", "timestamp", "bool", "uuid"}
SQLITE_TYPES = {"int": "INTEGER", "float": "REAL", "bool": "INTEGER"}
DDL_TYPES = {"int": "BIGINT", "float": "DOUBLE PRECISION", "text": "VARCHAR(1000)", "date": "DATE",
             "timestamp": "TIMESTAMP", "bool": "BOOLEAN", "uuid": "VARCHAR(36)"}
QUOTES = {"ansi": '""', "postgres": '""', "redshift": '""', "snowflake": '""', "sqlite": '""',
          "databricks": "``", "mysql": "``", "sqlserver": "[]"}
UNIQUE_TRIES = 1000


class SpecError(Exception):
    pass


# --------------------------------------------------------------------------- generators

def rng_for(seed, *parts) -> Random:
    h = hashlib.sha256("\x1f".join([str(seed)] + [str(p) for p in parts]).encode("utf-8")).digest()
    return Random(int.from_bytes(h[:8], "big"))


def parse_pattern(p: str):
    """Regex-lite -> list of (charset or literal, min, max)."""
    sets = {"d": "0123456789", "w": "abcdefghijklmnopqrstuvwxyz0123456789", "l": "abcdefghijklmnopqrstuvwxyz",
            "u": "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    out, i = [], 0
    while i < len(p):
        ch = p[i]
        if ch == "\\":
            if i + 1 >= len(p):
                raise SpecError(f"pattern ends with a backslash: {p!r}")
            n = p[i + 1]
            atom, i = ((True, sets[n]) if n in sets else (False, n)), i + 2
        elif ch == "[":
            j = p.find("]", i)
            if j < 0:
                raise SpecError(f"unclosed [ in pattern {p!r}")
            body, chars, k = p[i + 1:j], [], 0
            while k < len(body):
                if k + 2 < len(body) and body[k + 1] == "-":
                    chars += [chr(c) for c in range(ord(body[k]), ord(body[k + 2]) + 1)]
                    k += 3
                else:
                    chars.append(body[k]); k += 1
            if not chars:
                raise SpecError(f"empty [] in pattern {p!r}")
            atom, i = (True, "".join(chars)), j + 1
        else:
            atom, i = (False, ch), i + 1
        lo = hi = 1
        if i < len(p) and p[i] == "{":
            j = p.find("}", i)
            m = re.fullmatch(r"(\d+)(?:,(\d+))?", p[i + 1:j] if j > 0 else "")
            if not m:
                raise SpecError(f"bad quantifier in pattern {p!r}")
            lo = int(m.group(1)); hi = int(m.group(2) or lo); i = j + 1
        elif i < len(p) and p[i] == "?":
            lo, hi, i = 0, 1, i + 1
        out.append((atom, lo, hi))
    return out


def gen_pattern(parsed, r: Random) -> str:
    s = []
    for (is_set, chars), lo, hi in parsed:
        for _ in range(r.randint(lo, hi)):
            s.append(r.choice(chars) if is_set else chars)
    return "".join(s)


def parse_date(v, ts: bool):
    try:
        return dt.datetime.fromisoformat(v) if ts else dt.date.fromisoformat(v)
    except (TypeError, ValueError):
        raise SpecError(f"bad date {v!r} (ISO format expected)")


def make_generator(col: dict, table: str, seed, row_index_ref: list):
    g, r = col["generator"], rng_for(seed, table, col["name"])
    if g == "sequence":
        start, step = int(col.get("start", 1)), int(col.get("step", 1))
        return lambda: start + step * row_index_ref[0]
    if g == "constant":
        return lambda: col.get("value")
    if g == "bool":
        p = float(col.get("true_rate", 0.5))
        return lambda: r.random() < p
    if g in ("choice", "zipf"):
        vals = col.get("values")
        if not isinstance(vals, list) or not vals:
            raise SpecError(f"{table}.{col['name']}: '{g}' needs a non-empty 'values' list")
        if g == "zipf":
            s = float(col.get("s", 1.1))
            w = [1.0 / (k ** s) for k in range(1, len(vals) + 1)]
        else:
            w = col.get("weights") or [1] * len(vals)
            if len(w) != len(vals) or any((not isinstance(x, (int, float))) or x < 0 for x in w) or sum(w) <= 0:
                raise SpecError(f"{table}.{col['name']}: weights must be non-negative numbers, one per value")
        return lambda: r.choices(vals, weights=w, k=1)[0]
    if g == "int_range":
        lo, hi = int(col.get("min", 0)), int(col.get("max", 100))
        return lambda: r.randint(lo, hi)
    if g == "float_range":
        lo, hi, d = float(col.get("min", 0)), float(col.get("max", 1)), int(col.get("decimals", 2))
        return lambda: round(r.uniform(lo, hi), d)
    if g in ("date_range", "timestamp_range"):
        ts = g == "timestamp_range"
        a, b = parse_date(col.get("start", "2026-01-01"), ts), parse_date(col.get("end", "2026-12-31"), ts)
        if b < a:
            raise SpecError(f"{table}.{col['name']}: end before start")
        if ts:
            span = int((b - a).total_seconds())
            return lambda: (a + dt.timedelta(seconds=r.randint(0, span))).isoformat(sep=" ")
        span = (b - a).days
        return lambda: (a + dt.timedelta(days=r.randint(0, span))).isoformat()
    if g == "uuid":
        return lambda: str(uuid.UUID(int=r.getrandbits(128), version=4))
    if g == "pattern":
        parsed = parse_pattern(col.get("pattern", ""))
        return lambda: gen_pattern(parsed, r)
    if g == "email":
        dom = col.get("domain", "example.com")
        if not (dom == "example.com" or dom.endswith(".example.com") or dom in ("example.org", "example.net")):
            raise SpecError(f"{table}.{col['name']}: email domain must be a reserved example domain")
        return lambda: f"{r.choice(FIRST).lower()}.{r.choice(LAST).lower()}{r.randint(1, 9999)}@{dom}"
    if g == "phone":
        return lambda: f"555-555-01{r.randint(0, 99):02d}"
    if g == "name":
        return lambda: f"{r.choice(FIRST)} {r.choice(LAST)}"
    if g == "first_name":
        return lambda: r.choice(FIRST)
    if g == "last_name":
        return lambda: r.choice(LAST)
    if g == "lorem":
        lo, hi = (col.get("words") or [3, 8])[:2]
        mx = col.get("max_length")
        def lorem():
            s = " ".join(r.choice(LOREM) for _ in range(r.randint(int(lo), int(hi))))
            return s[:int(mx)] if mx else s
        return lorem
    raise SpecError(f"{table}.{col['name']}: unknown generator {g!r}")


# --------------------------------------------------------------------------- spec

def load_spec(path: str) -> dict:
    try:
        spec = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SpecError(f"cannot read spec {path}: {e}")
    validate(spec)
    return spec


def validate(spec: dict) -> list:
    """Check the spec and return the tables in FK dependency order."""
    tables = spec.get("tables")
    if not isinstance(tables, list) or not tables:
        raise SpecError("spec needs a non-empty 'tables' list")
    by = {}
    for t in tables:
        if not t.get("name") or t["name"] in by:
            raise SpecError(f"table name missing or duplicated: {t.get('name')!r}")
        by[t["name"]] = t
        if not isinstance(t.get("rows", 0), int) or t.get("rows", 0) < 0:
            raise SpecError(f"{t['name']}: rows must be a non-negative integer")
        names = set()
        for c in t.get("columns", []):
            if not c.get("name") or c["name"] in names:
                raise SpecError(f"{t['name']}: column name missing or duplicated: {c.get('name')!r}")
            names.add(c["name"])
            if c.get("fk"):
                c.setdefault("generator", "fk")
            c.setdefault("generator", "lorem")
            if c["generator"] not in GENERATORS:
                raise SpecError(f"{t['name']}.{c['name']}: unknown generator {c['generator']!r}")
            if c.get("type", "text") not in TYPES:
                raise SpecError(f"{t['name']}.{c['name']}: unknown type {c.get('type')!r}")
            if not 0 <= float(c.get("null_rate", 0)) <= 1:
                raise SpecError(f"{t['name']}.{c['name']}: null_rate must be within 0..1")
            if c["generator"] == "fk" and not c.get("fk"):
                raise SpecError(f"{t['name']}.{c['name']}: generator fk needs 'fk': 'table.column'")
    for t in tables:
        for c in t.get("columns", []):
            if c.get("fk"):
                pt, _, pc = c["fk"].partition(".")
                if pt not in by or pc not in {x["name"] for x in by[pt].get("columns", [])}:
                    raise SpecError(f"{t['name']}.{c['name']}: fk target {c['fk']!r} not in spec")
    order, state = [], {}

    def visit(n, path):
        if state.get(n) == 2:
            return
        if state.get(n) == 1:
            raise SpecError("FK cycle: " + " -> ".join(path + [n]))
        state[n] = 1
        for c in by[n].get("columns", []):
            if c.get("fk"):
                dep = c["fk"].split(".")[0]
                if dep != n:
                    visit(dep, path + [n])
        state[n] = 2
        order.append(by[n])
    for t in tables:
        visit(t["name"], [])
    return order


def tenant_keys(spec: dict) -> list:
    t = spec.get("tenants")
    if not t:
        return []
    n = int(t.get("count", 0))
    if n < 1:
        raise SpecError("tenants.count must be >= 1")
    return [f"{t.get('prefix', 'tenant_')}{i:03d}" for i in range(1, n + 1)]


def generate(spec: dict, seed=None) -> dict:
    """Return {table: (columns, rows)} in dependency order."""
    seed = spec.get("seed", 0) if seed is None else seed
    order = validate(spec)
    tenants = tenant_keys(spec)
    tcol = (spec.get("tenants") or {}).get("column", "tenant_key")
    data: dict = {}
    for t in order:
        name, cols = t["name"], t.get("columns", [])
        scoped = bool(tenants) and t.get("tenant_scoped", True)
        header = ([tcol] if scoped else []) + [c["name"] for c in cols]
        idx = [0]
        gens = {c["name"]: (None if c["generator"] == "fk" else make_generator(c, name, seed, idx)) for c in cols}
        nulls = {c["name"]: rng_for(seed, name, c["name"], "null") for c in cols}
        fkr = {c["name"]: rng_for(seed, name, c["name"], "fk") for c in cols if c.get("fk")}
        seen = {c["name"]: set() for c in cols if c.get("unique")}
        rows = []
        for tk in (tenants if scoped else [None]):
            for _ in range(int(t.get("rows", 0))):
                row = {tcol: tk} if scoped else {}
                for c in cols:
                    cn = c["name"]
                    if float(c.get("null_rate", 0)) and nulls[cn].random() < float(c["null_rate"]):
                        row[cn] = None
                        continue
                    for _try in range(UNIQUE_TRIES):
                        if c.get("fk"):
                            v = pick_fk(data, c["fk"], tk, tcol, fkr[cn], name, cn)
                        else:
                            v = gens[cn]()
                        if not c.get("unique") or v not in seen[cn]:
                            break
                    else:
                        raise SpecError(f"{name}.{cn}: could not find a unique value in {UNIQUE_TRIES} tries "
                                        "(widen the generator or lower rows)")
                    if c.get("unique"):
                        seen[cn].add(v)
                    row[cn] = cast(v, c.get("type", "text"))
                rows.append([row[h] for h in header])
                idx[0] += 1
        data[name] = (header, rows)
    return data


def pick_fk(data, ref, tk, tcol, r: Random, table, col):
    pt, _, pc = ref.partition(".")
    header, rows = data[pt]
    i = header.index(pc)
    ti = header.index(tcol) if tk is not None and tcol in header else None
    pool = [row[i] for row in rows if row[i] is not None and (ti is None or row[ti] == tk)]
    if not pool:
        raise SpecError(f"{table}.{col}: fk {ref} has no parent rows" + (f" for tenant {tk}" if tk else ""))
    return r.choice(pool)


def cast(v, typ):
    if v is None:
        return None
    if typ == "int":
        return int(v)
    if typ == "float":
        return float(v)
    if typ == "bool":
        return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "t", "yes", "y")
    return v if isinstance(v, str) else str(v)


# --------------------------------------------------------------------------- output

def csv_cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return repr(v) if isinstance(v, float) else str(v)


def write_csv(data: dict, out: Path) -> list:
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for name, (header, rows) in data.items():
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(header)
        w.writerows([[csv_cell(v) for v in row] for row in rows])
        p = out / f"{name}.csv"
        p.write_bytes(buf.getvalue().encode("utf-8"))
        files.append(p)
    return files


def qi(name: str, dialect: str) -> str:
    o, c = QUOTES[dialect]
    return o + name.replace(c, c + c) + c


def sql_lit(v, dialect: str) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return ("1" if v else "0") if dialect in ("sqlite", "sqlserver") else ("TRUE" if v else "FALSE")
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v)
    if dialect in ("databricks", "mysql", "snowflake"):
        s = s.replace("\\", "\\\\")
    return "'" + s.replace("'", "''") + "'"


def col_types(spec: dict) -> dict:
    tcol = (spec.get("tenants") or {}).get("column", "tenant_key")
    out = {}
    for t in spec["tables"]:
        m = {c["name"]: c.get("type", "text") for c in t.get("columns", [])}
        m.setdefault(tcol, "text")
        out[t["name"]] = m
    return out


def render_sql(data: dict, spec: dict, dialect: str, ddl: bool) -> str:
    types, lines = col_types(spec), [f"-- synth_data.py: fake data, seed {spec.get('seed', 0)}, dialect {dialect}"]
    for name, (header, rows) in data.items():
        if ddl:
            cols = ", ".join(f"{qi(h, dialect)} {DDL_TYPES[types[name][h]]}" for h in header)
            lines.append(f"CREATE TABLE {qi(name, dialect)} ({cols});")
        cl = ", ".join(qi(h, dialect) for h in header)
        for row in rows:
            lines.append(f"INSERT INTO {qi(name, dialect)} ({cl}) VALUES ({', '.join(sql_lit(v, dialect) for v in row)});")
    return "\n".join(lines) + "\n"


def write_sqlite(data: dict, spec: dict, out: Path) -> None:
    if out.exists():
        out.unlink()
    out.parent.mkdir(parents=True, exist_ok=True)
    types = col_types(spec)
    con = sqlite3.connect(str(out))
    try:
        for name, (header, rows) in data.items():
            cols = ", ".join(f"{qi(h, 'sqlite')} {SQLITE_TYPES.get(types[name][h], 'TEXT')}" for h in header)
            con.execute(f"CREATE TABLE {qi(name, 'sqlite')} ({cols})")
            ph = ", ".join("?" for _ in header)
            con.executemany(f"INSERT INTO {qi(name, 'sqlite')} VALUES ({ph})",
                            [[(int(v) if isinstance(v, bool) else v) for v in r] for r in rows])
        con.commit()
    finally:
        con.close()


# --------------------------------------------------------------------------- derive

def map_column(r: dict) -> dict:
    name, typ = r["column_name"].strip(), r.get("data_type", "").strip().lower()
    n = name.lower()
    c = {"name": name}
    if r.get("is_nullable", "").strip().upper() == "YES":
        c["null_rate"] = 0.05
    if any(k in typ for k in ("int", "serial")):
        c.update(type="int", generator="int_range", min=1, max=1000)
    elif any(k in typ for k in ("numeric", "decimal", "double", "real", "float", "number", "money")):
        scale = r.get("numeric_scale", "").strip()
        c.update(type="float", generator="float_range", min=0, max=1000, decimals=int(scale) if scale.isdigit() else 2)
    elif "bool" in typ:
        c.update(type="bool", generator="bool")
    elif "timestamp" in typ or "datetime" in typ:
        c.update(type="timestamp", generator="timestamp_range", start="2026-01-01T00:00:00", end="2026-12-31T23:59:59")
    elif typ == "date":
        c.update(type="date", generator="date_range", start="2026-01-01", end="2026-12-31")
    elif "uuid" in typ or n.endswith("uuid") or n.endswith("guid"):
        c.update(type="uuid", generator="uuid")
    elif "email" in n:
        c.update(type="text", generator="email")
    elif "phone" in n:
        c.update(type="text", generator="phone")
    elif n in ("name", "full_name") or n.endswith("_name") and ("person" in n or "contact" in n or "customer" in n):
        c.update(type="text", generator="name")
    else:
        c.update(type="text", generator="lorem", words=[1, 4])
        ml = r.get("character_maximum_length", "").strip()
        if ml.isdigit():
            c["max_length"] = int(ml)
    if r.get("ordinal_position", "").strip() == "1" and n.endswith("id") and c["type"] == "int":
        c.update(generator="sequence", start=1, unique=True)
        c.pop("null_rate", None); c.pop("min", None); c.pop("max", None)
    return c


def profile_lookup(profile, table_keys, col):
    if not profile:
        return None
    tabs = profile.get("tables", profile)
    if isinstance(tabs, list):
        tabs = {t.get("name") or t.get("table"): t for t in tabs}
    for k in table_keys:
        t = tabs.get(k)
        if t:
            cols = t.get("columns", t)
            if isinstance(cols, list):
                cols = {x.get("name") or x.get("column"): x for x in cols}
            return cols.get(col)
    return None


def _profile_bound(v, kind: str):
    """A data-profile min/max as a generator bound, or None ("suppressed", unparsable, missing)."""
    if v is None or isinstance(v, (bool, list, dict)) or v == "suppressed":
        return None
    if kind in ("int_range", "float_range"):
        try:
            return int(v) if kind == "int_range" and float(v) == int(float(v)) else float(v)
        except (TypeError, ValueError):
            return None
    text = str(v).strip().replace("Z", "")
    try:
        if kind == "timestamp_range":
            return dt.datetime.fromisoformat(text.replace(" ", "T")).isoformat()
        return dt.date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _coerce(v, typ: str):
    try:
        if typ == "int":
            return int(float(v))
        if typ == "float":
            return float(v)
    except (TypeError, ValueError):
        pass
    return v


def apply_profile(c: dict, p: dict) -> None:
    """Fold one data-profile column into a derived column spec.

    Accepts data_profile.py output (null_pct in percent, top_values as [value, count] pairs or the
    string "suppressed", min/max possibly "suppressed") and the older {"value", "count"} / null_rate
    shapes. top_values becomes a weighted choice only for a text/int/bool code list: its top values
    cover every distinct value and values repeat. Float/date/timestamp, high-cardinality, all-unique
    and name-detected personal columns (email, phone, name, uuid) keep their generator, bounded by
    min/max where it has a range, so sampled real values are not replayed."""
    if p.get("null_rate") is not None:
        c["null_rate"] = round(float(p["null_rate"]), 4)
    elif p.get("null_pct") is not None:
        c["null_rate"] = round(float(p["null_pct"]) / 100, 4)
    top = p.get("top_values", p.get("top"))
    if not isinstance(top, list):
        top = None
    if top:
        distinct = p.get("distinct")
        complete = p.get("top_values_exact", True) and (distinct is None or int(distinct) <= len(top))
        continuous = c.get("type") in ("float", "date", "timestamp")
        # a code list repeats its values; a column where every value is distinct is an identifier
        non_null = (p.get("count") or 0) - (p.get("nulls") or 0)
        all_unique = distinct is not None and non_null > 0 and int(distinct) >= non_null
        personal = c.get("generator") in ("email", "phone", "name", "first_name", "last_name", "uuid")
        if not complete or continuous or all_unique or personal:
            top = None
    if top and c.get("generator") not in ("sequence",):
        vals, wts = [], []
        for x in top:
            if isinstance(x, dict):
                v, n = x.get("value"), x.get("count", 1)
            elif isinstance(x, (list, tuple)) and len(x) == 2:
                v, n = x
            else:
                v, n = x, 1
            vals.append(_coerce(v, c.get("type", "text")))
            wts.append(n)
        c.update(generator="choice", values=vals, weights=wts)
        for k in ("min", "max", "start", "end", "decimals", "words"):
            c.pop(k, None)
    elif c.get("generator") in ("int_range", "float_range", "date_range", "timestamp_range"):
        g = c["generator"]
        lo, hi = _profile_bound(p.get("min"), g), _profile_bound(p.get("max"), g)
        if lo is not None and hi is not None:
            numeric = g in ("int_range", "float_range")
            c["min" if numeric else "start"], c["max" if numeric else "end"] = lo, hi


PROFILE_TYPES = {"int": "bigint", "decimal": "decimal", "date": "date", "timestamp": "timestamp",
                 "bool": "boolean", "str": "varchar", "empty": "varchar"}


def columns_from_profile(profile: dict) -> list:
    """catalog-style column records from data_profile.py output, for `derive` without --columns."""
    tabs = profile.get("tables", [])
    if isinstance(tabs, dict):
        tabs = [dict(t, table=k) for k, t in tabs.items()]
    recs = []
    for t in tabs:
        full = str(t.get("table") or t.get("name") or "")
        schema, _, table = full.rpartition(".")
        cols = t.get("columns", [])
        if isinstance(cols, dict):
            cols = [dict(v, name=k) for k, v in cols.items()]
        for i, col in enumerate(cols, 1):
            recs.append({"table_schema": schema, "table_name": table, "column_name": str(col.get("name", "")),
                         "data_type": PROFILE_TYPES.get(col.get("inferred_type", "str"), "varchar"),
                         "is_nullable": "YES" if col.get("nulls") else "NO",
                         "ordinal_position": str(col.get("position", i))})
    return recs


def derive(columns_path, profile_path, rows: int, tenants: int, seed: int) -> dict:
    profile = json.loads(Path(profile_path).read_text(encoding="utf-8")) if profile_path else None
    if columns_path:
        with open(columns_path, encoding="utf-8-sig", newline="") as f:
            recs = [{(k or "").strip().lower(): (v or "") for k, v in r.items()} for r in csv.DictReader(f)]
        if not recs or "column_name" not in recs[0] or "table_name" not in recs[0]:
            raise SpecError(f"{columns_path}: needs table_schema, table_name, column_name")
    elif isinstance(profile, dict):
        recs = columns_from_profile(profile)
        if not recs:
            raise SpecError(f"{profile_path}: no tables/columns in the profile")
    else:
        raise SpecError("derive needs --columns, --profile, or both")
    tables: dict = {}
    recs.sort(key=lambda r: (r.get("table_schema", ""), r["table_name"],
                             int(r.get("ordinal_position") or 0) if (r.get("ordinal_position") or "0").isdigit() else 0))
    for r in recs:
        s, t = r.get("table_schema", "").strip(), r["table_name"].strip()
        tname = f"{s}_{t}" if s else t
        tab = tables.setdefault(tname, {"name": tname, "rows": rows, "columns": []})
        c = map_column(r)
        p = profile_lookup(profile, [f"{s}.{t}", t, tname], c["name"])
        if p:
            apply_profile(c, p)
        tab["columns"].append(c)
    spec = {"seed": seed, "tables": list(tables.values())}
    if tenants:
        spec["tenants"] = {"count": tenants, "column": "tenant_key"}
    validate(json.loads(json.dumps(spec)))
    return spec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--spec", required=True)
    g.add_argument("--format", choices=("csv", "sql", "sqlite"), default="csv")
    g.add_argument("--out", required=True)
    g.add_argument("--seed", type=int)
    g.add_argument("--dialect", choices=sorted(QUOTES), default="ansi")
    g.add_argument("--ddl", action="store_true", help="emit CREATE TABLE before the INSERTs (sql format)")
    d = sub.add_parser("derive")
    d.add_argument("--columns", help="catalog columns.csv; optional when --profile is given")
    d.add_argument("--profile")
    d.add_argument("--rows", type=int, default=100)
    d.add_argument("--tenants", type=int, default=0)
    d.add_argument("--seed", type=int, default=42)
    d.add_argument("--out", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--spec", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "derive":
            spec = derive(a.columns, a.profile, a.rows, a.tenants, a.seed)
            with open(Path(a.out), "w", encoding="utf-8", newline="\n") as fh:  # write_text(newline=) is 3.10+
                fh.write(json.dumps(spec, indent=2) + "\n")
            print(f"wrote {a.out}: {len(spec['tables'])} tables; review generators before use")
            return 0
        spec = load_spec(a.spec)
        if a.cmd == "validate":
            print("spec ok: " + ", ".join(t["name"] for t in validate(spec)))
            return 0
        data = generate(spec, a.seed)
        out = Path(a.out)
        if a.format == "csv":
            files = write_csv(data, out)
            print(f"wrote {len(files)} CSV files to {out}")
        elif a.format == "sql":
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(render_sql(data, spec, a.dialect, a.ddl).encode("utf-8"))
            print(f"wrote {out}")
        else:
            write_sqlite(data, spec, out)
            print(f"wrote {out}")
        for name, (_, rows) in data.items():
            print(f"  {name}: {len(rows)} rows")
        return 0
    except (SpecError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
