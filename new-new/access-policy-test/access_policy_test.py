#!/usr/bin/env python3
"""access_policy_test.py - prove data segregation by querying AS each role, and fail on any leak.

Answers "does each role see exactly what it should - and nothing of anyone else's?". Policies can
look right and still leak: a view that runs as its owner, a grant on the base table nobody revoked,
a mask that only covers one of two views, an aggregate that shows a group of one. Reading the DDL
proves none of that. This connects (or switches role) per test, runs the query as that role, and
compares what came back against ground truth read by an owner role.

A matrix lists role x object -> expectation:
    rows_only_tenant: X                       every visible row belongs to tenant X (zero foreign rows)
    row_count_equals_owner_view_for_tenant: X  the role sees exactly as many rows as the owner sees
                                              for tenant X (nothing hidden, nothing extra)
    column_masked: col                        no visible value of col equals any raw value of col
                                              (and matches the object's mask pattern, if given)
    denied: true                              reading the object raises a permission error
    min_group_size: k                         every group count in an aggregate is >= k

With "auto": true every tenant role also gets the standard set, on every object it is granted:
zero rows of other tenants, a count equal to ground truth, every masked column masked, and DENIED on
every object it is not granted (so a direct base-table read fails when only the view is granted).

Usage:
    python access_policy_test.py run      --matrix matrix.json [--seed] [--db file.sqlite]
                                          [--junit out/access-policy.xml] [--evidence out/evidence.md]
    python access_policy_test.py seed-sql --matrix matrix.json        # fake-tenant INSERTs for a real CI db
    python access_policy_test.py list     --matrix matrix.json        # the expanded test list, no queries

Inputs:
    --matrix     copy access-policy-test.example.json. `adapter.type` is sqlite (built in: simulates
                 row-level security with one view per role) or postgres / snowflake / sqlserver /
                 databricks (adapters in <vendor>/adapter.py; drivers are imported only when used,
                 credentials come from env vars named in the matrix - never from the file).
    --seed       sqlite only: create the tables and fake tenants from `sqlite.seed`. In-memory
                 databases are always seeded.
    --db         sqlite only: database file (overrides adapter.database).

Outputs:
    --junit      JUnit XML, one testcase per check (default access-policy-junit.xml)
    --evidence   Markdown evidence pack: UTC timestamp, matrix sha256, adapter, and per test the
                 role, object, expectation, query, result and detail (default access-policy-evidence.md)
    Values are never written: evidence holds counts and verdicts, so a leak report is not itself a leak.

Exit codes: 0 every check passed, 1 any leak / failed check / query error, 2 bad matrix or adapter.
Standard library only (vendor drivers optional, inside vendor folders).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
VERSION = "0.1.0"
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}(\.[A-Za-z_][A-Za-z0-9_]{0,62}){0,2}$")
TENANT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
EXPECTATIONS = ("rows_only_tenant", "row_count_equals_owner_view_for_tenant", "column_masked",
                "denied", "min_group_size")
VENDORS = ("postgres", "snowflake", "sqlserver", "databricks")


class MatrixError(Exception):
    """The matrix or adapter config is unusable: exit 2."""


class Denied(Exception):
    """The database refused the read for lack of privilege. Adapters raise exactly this."""


# ---------------------------------------------------------------- matrix

def _check(value, pattern, what):
    if not isinstance(value, str) or not pattern.match(value):
        raise MatrixError(f"{what} {value!r} is not a valid identifier")
    return value


def load_matrix(path):
    p = Path(path)
    try:
        data = p.read_bytes()
        raw = json.loads(data.decode("utf-8"))
    except (OSError, ValueError) as e:
        raise MatrixError(f"cannot read matrix {path}: {e}")
    m = validate(raw)
    m["_sha256"] = hashlib.sha256(data).hexdigest()
    m["_path"] = str(p)
    return m


def validate(raw):
    if not isinstance(raw, dict):
        raise MatrixError("matrix must be a JSON object")
    m = dict(raw)
    m.setdefault("adapter", {"type": "sqlite", "database": ":memory:"})
    if m["adapter"].get("type") not in ("sqlite",) + VENDORS:
        raise MatrixError(f"adapter.type must be sqlite or one of {VENDORS}")
    m["tenant_key"] = _check(m.get("tenant_key", "tenant_id"), IDENT, "tenant_key")
    m["owner_role"] = _check(m.get("owner_role", "owner"), IDENT, "owner_role")
    m["tenants"] = [_check(t, TENANT, "tenant") for t in m.get("tenants") or []]
    if len(m["tenants"]) < 2:
        raise MatrixError("list at least two tenants: isolation needs someone to be isolated from")
    objects = m.get("objects") or {}
    if not objects:
        raise MatrixError("matrix lists no objects")
    for name, o in objects.items():
        _check(name, QUALIFIED, "object")
        o.setdefault("kind", "table")
        if o["kind"] not in ("table", "view", "aggregate"):
            raise MatrixError(f"object {name}: kind must be table, view or aggregate")
        if o.get("base"):
            _check(o["base"], QUALIFIED, f"{name}.base")
        for col, pattern in (o.get("masked") or {}).items():
            _check(col, IDENT, f"{name} masked column")
            try:
                re.compile(pattern or ".*")
            except re.error as e:
                raise MatrixError(f"{name}.{col}: bad mask pattern ({e})")
        if o["kind"] == "aggregate":
            _check(o.get("count_column", ""), IDENT, f"{name}.count_column")
    roles = m.get("roles") or {}
    if not roles:
        raise MatrixError("matrix lists no roles")
    for name, r in roles.items():
        _check(name, IDENT, "role")
        if r.get("tenant") is not None and r["tenant"] not in m["tenants"]:
            raise MatrixError(f"role {name}: tenant {r['tenant']!r} is not in tenants")
        for g in r.get("grants") or []:
            if g not in objects:
                raise MatrixError(f"role {name}: grant {g!r} is not a listed object")
        if r.get("principal"):
            _check(r["principal"], IDENT, f"role {name} principal")
    for t in m.get("tests") or []:
        if t.get("role") not in roles and t.get("role") != m["owner_role"]:
            raise MatrixError(f"test {t.get('id')}: unknown role {t.get('role')!r}")
        if t.get("object") not in objects:
            raise MatrixError(f"test {t.get('id')}: unknown object {t.get('object')!r}")
        exp = t.get("expect") or {}
        if not exp or any(k not in EXPECTATIONS for k in exp):
            raise MatrixError(f"test {t.get('id')}: expect must use {', '.join(EXPECTATIONS)}")
        for k in ("rows_only_tenant", "row_count_equals_owner_view_for_tenant"):
            if k in exp and exp[k] not in m["tenants"]:
                raise MatrixError(f"test {t.get('id')}: {k} names unknown tenant {exp[k]!r}")
        if "column_masked" in exp:
            _check(exp["column_masked"], IDENT, f"test {t.get('id')} column_masked")
        if "min_group_size" in exp and not (isinstance(exp["min_group_size"], int) and exp["min_group_size"] >= 1):
            raise MatrixError(f"test {t.get('id')}: min_group_size must be a positive integer")
        for k in (t.get("session") or {}):
            if not re.match(r"^[A-Za-z_][\w.]*$", k):
                raise MatrixError(f"test {t.get('id')}: bad session key {k!r}")
    m["objects"], m["roles"] = objects, roles
    return m


def expand(m):
    """Explicit tests plus, with auto, the standard checks for every role. Returns a list of dicts."""
    tests = []
    for i, t in enumerate(m.get("tests") or [], 1):
        for k, v in t["expect"].items():
            tests.append({"id": t.get("id", f"T{i:03d}") + ("" if len(t["expect"]) == 1 else f".{k}"),
                          "role": t["role"], "object": t["object"], "kind": k, "arg": v,
                          "session": t.get("session") or {}, "owner_object": t.get("owner_object")})
    if not m.get("auto", True):
        return tests
    objects = m["objects"]
    for role, r in m["roles"].items():
        grants = r.get("grants") or []
        tenant = r.get("tenant")
        for obj in grants:
            o = objects[obj]
            if o["kind"] == "aggregate":
                if o.get("min_group_size"):
                    tests.append(_auto(role, obj, "min_group_size", int(o["min_group_size"])))
                continue
            if tenant:
                tests.append(_auto(role, obj, "rows_only_tenant", tenant))
                tests.append(_auto(role, obj, "row_count_equals_owner_view_for_tenant", tenant))
            for col in (o.get("masked") or {}):
                tests.append(_auto(role, obj, "column_masked", col))
        for obj in objects:
            if obj not in grants:
                tests.append(_auto(role, obj, "denied", True))
    seen, out = set(), []
    for t in tests:
        key = (t["role"], t["object"], t["kind"], str(t["arg"]), json.dumps(t["session"], sort_keys=True))
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _auto(role, obj, kind, arg):
    suffix = f":{arg}" if kind == "column_masked" else ""
    return {"id": f"auto:{role}:{obj}:{kind}{suffix}", "role": role, "object": obj, "kind": kind, "arg": arg,
            "session": {}, "owner_object": None}


# ---------------------------------------------------------------- sqlite adapter (RLS simulation)

class SqliteAdapter:
    """Simulates per-role row-level security on sqlite, so the runner's logic is fully testable.

    Each role sees an object only if it is in the role's grants; otherwise Denied. A granted
    object with a definition in `sqlite.views` is served from a TEMP view built FOR THAT ROLE, with
    `:tenant` replaced by the role's tenant - the moral equivalent of a policy evaluated against
    the session identity. A granted object without a view definition is the raw table (which is
    exactly the leaky grant the tests exist to catch). The owner role reads everything directly.
    """

    name = "sqlite"

    def __init__(self, matrix, database=None):
        self.m = matrix
        cfg = matrix["adapter"]
        self.conn = sqlite3.connect(database or cfg.get("database", ":memory:"))
        self.views = (matrix.get("sqlite") or {}).get("views") or {}
        self._made = set()

    def describe(self):
        return "sqlite (RLS simulated with per-role views)"

    def _resolve(self, role, obj):
        if role == self.m["owner_role"]:
            if obj in self.views:
                return self._view(obj, role, None)
            return obj
        r = self.m["roles"].get(role)
        if r is None:
            raise Denied(f"role {role} does not exist")
        if obj not in (r.get("grants") or []):
            raise Denied(f"permission denied for {obj} to role {role}")
        if obj in self.views:
            return self._view(obj, role, r.get("tenant"))
        return obj

    def _view(self, obj, role, tenant):
        name = f"{obj.replace('.', '_')}__{role}"
        if name not in self._made:
            body = self.views[obj]
            lit = "NULL" if tenant is None else "'" + tenant.replace("'", "''") + "'"
            body = re.sub(r":tenant\b", lit, body)
            self.conn.execute(f'CREATE TEMP VIEW "{name}" AS {body}')
            self._made.add(name)
        return f'"{name}"'

    def query(self, role, obj, sql, params=(), session=None):
        phys = self._resolve(role, obj)
        cur = self.conn.execute(sql.format(obj=phys), tuple(params))
        cols = [d[0] for d in cur.description or ()]
        return cols, cur.fetchall()

    def seed(self):
        for stmt, params in seed_statements(self.m, "sqlite"):
            self.conn.execute(stmt, params)
        self.conn.commit()

    def close(self):
        self.conn.close()


# ---------------------------------------------------------------- seeding (fake tenants only)

def _fake(kind, n, tenant):
    if isinstance(kind, dict) and "choice" in kind:
        return kind["choice"][n % len(kind["choice"])]
    if isinstance(kind, dict) and "value" in kind:
        return kind["value"]
    return {
        "id": None,                                   # filled with a global sequence
        "tenant": tenant,
        "email": f"user{n:03d}.{tenant.replace('_', '')}@example.com",
        "phone": f"555-01{n % 100:02d}",
        "card": "4111111111111111",
        "amount": round(10 + (n * 37 % 1000) / 7, 2),
        "name": f"Test Person {n:03d}",
        "date": f"2026-01-{(n % 28) + 1:02d}",
    }.get(kind, f"{kind}-{n}")


def seed_statements(m, dialect="generic"):
    """(sql, params) pairs creating every seeded table and its fake rows. sqlite gets ? params;
    other dialects get literals so the output can be run by any client."""
    seed = (m.get("sqlite") or {}).get("seed") or m.get("seed") or {}
    out = []
    seq = 0
    for table, spec in seed.items():
        _check(table, QUALIFIED, "seed table")
        cols = spec.get("columns") or {}
        for c in cols:
            _check(c, IDENT, f"{table} seed column")
        if not cols:
            raise MatrixError(f"seed table {table} lists no columns")
        types = {"id": "INTEGER", "amount": "NUMERIC(12,2)"}
        ddl = ", ".join(f"{c} {types.get(k, 'VARCHAR(256)') if isinstance(k, str) else 'VARCHAR(256)'}"
                        for c, k in cols.items())
        out.append((f"CREATE TABLE {table} ({ddl})", ()))
        per = spec.get("rows_per_tenant", 5)
        for tenant in m["tenants"]:
            count = per.get(tenant, 0) if isinstance(per, dict) else int(per)
            for n in range(1, count + 1):
                seq += 1
                values = [seq if k == "id" else _fake(k, n, tenant) for k in cols.values()]
                if dialect == "sqlite":
                    out.append((f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                tuple(values)))
                else:
                    lits = ", ".join(str(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "''") + "'"
                                     for v in values)
                    out.append((f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({lits})", ()))
    return out


# ---------------------------------------------------------------- adapters

def make_adapter(m, database=None):
    kind = m["adapter"]["type"]
    if kind == "sqlite":
        return SqliteAdapter(m, database)
    path = HERE / kind / "adapter.py"
    spec = importlib.util.spec_from_file_location(f"access_policy_test_{kind}_adapter", path)
    if spec is None or not path.exists():
        raise MatrixError(f"adapter {kind} is missing ({path})")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("access_policy_test", sys.modules.get(__name__))
    spec.loader.exec_module(module)
    try:
        return module.make(m)
    except ImportError as e:
        raise MatrixError(f"{kind} driver is not installed ({e}); install it or use the sqlite adapter")


# ---------------------------------------------------------------- checks

def _base(m, t):
    obj = t["object"]
    return t.get("owner_object") or m["objects"][obj].get("base") or obj


def run_check(adapter, m, t):
    """Run one check. Returns (status, detail, queries). status: pass | fail | error."""
    key, owner, role, obj, arg = m["tenant_key"], m["owner_role"], t["role"], t["object"], t["arg"]
    sess = t["session"]
    queries = []

    def q(as_role, o, sql, params=()):
        queries.append(f"[{as_role}] " + sql.format(obj=o) + (f"   -- params {list(params)}" if params else ""))
        return adapter.query(as_role, o, sql, params, sess if as_role == role else {})

    kind = t["kind"]
    if kind == "denied":
        try:
            _, rows = q(role, obj, "SELECT COUNT(*) FROM {obj}")
        except Denied:
            return "pass", "read refused with a permission error", queries
        return "fail", f"LEAK: read succeeded ({rows[0][0] if rows else '?'} rows visible); expected denied", queries

    if kind == "rows_only_tenant":
        _, rows = q(role, obj, f"SELECT {key} FROM {{obj}}")
        foreign = sum(1 for (v,) in rows if v != arg)
        others = sorted({str(v) for (v,) in rows if v != arg})
        if foreign:
            return "fail", f"LEAK: {foreign} of {len(rows)} visible rows belong to other tenants ({', '.join(others)})", queries
        note = "  (vacuous: zero rows visible; see the count check)" if not rows else ""
        return "pass", f"{len(rows)} rows visible, 0 of other tenants{note}", queries

    if kind == "row_count_equals_owner_view_for_tenant":
        base = _base(m, t)
        _, truth = q(owner, base, f"SELECT COUNT(*) FROM {{obj}} WHERE {key} = ?", (arg,))
        _, seen = q(role, obj, "SELECT COUNT(*) FROM {obj}")
        want, got = truth[0][0], seen[0][0]
        if want != got:
            return "fail", (f"{'LEAK: ' if got > want else ''}role sees {got} rows; owner ground truth for "
                            f"{arg} is {want}"), queries
        return "pass", f"role sees {got} rows = owner ground truth for {arg}", queries

    if kind == "column_masked":
        col = arg
        base = _base(m, t)
        _, raw = q(owner, base, f"SELECT DISTINCT {col} FROM {{obj}}")
        raw_values = {str(v) for (v,) in raw if v not in (None, "")}
        _, seen = q(role, obj, f"SELECT {col} FROM {{obj}}")
        values = [str(v) for (v,) in seen if v not in (None, "")]
        exposed = sum(1 for v in values if v in raw_values)
        pattern = (m["objects"][obj].get("masked") or {}).get(col)
        off_pattern = sum(1 for v in values if pattern and not re.fullmatch(pattern, v))
        if exposed:
            return "fail", f"LEAK: {exposed} of {len(seen)} values of {col} equal a raw value", queries
        if off_pattern:
            return "fail", f"{off_pattern} of {len(seen)} values of {col} do not match the mask pattern", queries
        note = "  (vacuous: no non-empty values visible)" if not values else ""
        return "pass", f"{len(values)} non-empty values of {col}, none equal to a raw value{note}", queries

    if kind == "min_group_size":
        col = m["objects"][obj].get("count_column")
        if not col:
            return "error", f"object {obj} has no count_column", queries
        _, rows = q(role, obj, f"SELECT {col} FROM {{obj}}")
        small = 0
        for (v,) in rows:
            if v is None or (isinstance(v, str) and v.startswith("<")):
                continue                              # suppressed cell, as intended
            try:
                if int(v) < arg:
                    small += 1
            except (TypeError, ValueError):
                return "error", f"{col} holds a non-numeric value", queries
        if small:
            return "fail", f"LEAK: {small} of {len(rows)} groups are smaller than {arg}", queries
        return "pass", f"{len(rows)} groups, all >= {arg} or suppressed", queries
    return "error", f"unknown expectation {kind}", queries


def preflight(adapter, m):
    """Ground truth must be ground truth: the owner must see rows of at least two tenants."""
    key, owner = m["tenant_key"], m["owner_role"]
    bases = sorted({o.get("base") or n for n, o in m["objects"].items() if o["kind"] != "aggregate"})
    results = []
    for b in bases:
        t = {"id": f"preflight:{owner}:{b}", "role": owner, "object": b, "kind": "owner_sees_all_tenants",
             "arg": "", "session": {}}
        query = f"SELECT DISTINCT {key} FROM {b}"
        try:
            _, rows = adapter.query(owner, b, f"SELECT DISTINCT {key} FROM {{obj}}", (), {})
            seen = {r[0] for r in rows}
            if len(seen & set(m["tenants"])) >= 2:
                results.append((t, "pass", f"owner sees {len(seen)} tenants", [f"[{owner}] {query}"]))
            else:
                results.append((t, "error", f"owner sees only {len(seen)} tenant(s); ground truth would be "
                                            f"filtered too - use a role that bypasses row policies",
                                [f"[{owner}] {query}"]))
        except MatrixError:
            raise
        except Denied:
            results.append((t, "error", "owner role was denied; it cannot provide ground truth", [query]))
        except Exception as e:  # noqa: BLE001 - reported, and fails the run
            results.append((t, "error", f"{type(e).__name__}: {str(e).splitlines()[0][:200]}", [query]))
    return results


def run_all(adapter, m):
    results = preflight(adapter, m)
    for t in expand(m):
        start = time.perf_counter()
        try:
            status, detail, queries = run_check(adapter, m, t)
        except MatrixError:
            raise
        except Denied as e:
            status, detail, queries = "error", f"unexpected permission error: {str(e)[:200]}", []
        except Exception as e:  # noqa: BLE001 - a query error is a failed check, never a pass
            status, detail, queries = "error", f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}", []
        t["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 1)
        results.append((t, status, detail, queries))
    return results


# ---------------------------------------------------------------- reports

def expectation_text(t):
    return f"{t['kind']}" + ("" if t["arg"] in (True, "") else f": {t['arg']}") + \
        (f"  (session {json.dumps(t['session'], sort_keys=True)})" if t.get("session") else "")


def write_junit(path, results, suite="access-policy-test"):
    fails = sum(1 for _, s, _, _ in results if s == "fail")
    errors = sum(1 for _, s, _, _ in results if s == "error")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuite name={quoteattr(suite)} tests="{len(results)}" failures="{fails}" errors="{errors}">']
    for t, status, detail, queries in results:
        lines.append(f'  <testcase classname={quoteattr(t["role"])} name={quoteattr(t["id"])} '
                     f'time="{t.get("elapsed_ms", 0) / 1000:.3f}">')
        if status == "fail":
            lines.append(f'    <failure message={quoteattr(detail)}>{escape(chr(10).join(queries))}</failure>')
        elif status == "error":
            lines.append(f'    <error message={quoteattr(detail)}>{escape(chr(10).join(queries))}</error>')
        lines.append("  </testcase>")
    lines.append("</testsuite>")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def write_evidence(path, results, m, adapter_desc, now):
    total = len(results)
    passed = sum(1 for _, s, _, _ in results if s == "pass")
    leaks = sum(1 for _, s, d, _ in results if s == "fail" and d.startswith("LEAK"))
    verdict = "PASS" if passed == total else "FAIL"
    out = [f"# Access policy evidence: {verdict}", "",
           "| Field | Value |", "|---|---|",
           f"| Generated (UTC) | {now} |",
           f"| Tool | access_policy_test.py {VERSION} |",
           f"| Matrix | `{_cell(Path(m.get('_path', 'matrix')).name)}` |",
           f"| Matrix sha256 | `{m.get('_sha256', '')}` |",
           f"| Adapter | {_cell(adapter_desc)} |",
           f"| Tenants | {', '.join(m['tenants'])} |",
           f"| Checks | {total} ({passed} passed, {total - passed} failed or errored, {leaks} leaks) |",
           "", "Values are never recorded here: only counts and verdicts.", "",
           "## Results", "",
           "| # | Test | Role | Object | Expectation | Result | Detail |",
           "|---|---|---|---|---|---|---|"]
    for i, (t, status, detail, _) in enumerate(results, 1):
        out.append(f"| {i} | `{_cell(t['id'])}` | {_cell(t['role'])} | {_cell(t['object'])} | "
                   f"{_cell(expectation_text(t))} | **{status.upper()}** | {_cell(detail)} |")
    out += ["", "## Queries", ""]
    for i, (t, status, _, queries) in enumerate(results, 1):
        out.append(f"### {i}. {t['id']}: {status.upper()}")
        out.append("```sql")
        out.extend(queries or ["-- (no query completed)"])
        out.append("```")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- CLI

def cmd_run(args):
    m = load_matrix(args.matrix)
    adapter = make_adapter(m, args.db)
    try:
        if m["adapter"]["type"] == "sqlite":
            mem = (args.db or m["adapter"].get("database", ":memory:")) == ":memory:"
            if args.seed or mem:
                adapter.seed()
        elif args.seed:
            raise MatrixError("--seed is sqlite only; use `seed-sql` and your migration tool for a real db")
        results = run_all(adapter, m)
    finally:
        adapter.close()
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_junit(args.junit, results)
    write_evidence(args.evidence, results, m, adapter.describe(), now)
    bad = [(t, s, d) for t, s, d, _ in results if s != "pass"]
    for t, s, d in bad:
        print(f"{s.upper():5} {t['id']}  {d}")
    print(f"{len(results) - len(bad)}/{len(results)} checks passed; junit {args.junit}; evidence {args.evidence}")
    return 1 if bad else 0


def cmd_seed_sql(args):
    m = load_matrix(args.matrix)
    print(f"-- fake tenants for {', '.join(m['tenants'])}; generated by access_policy_test.py")
    for stmt, _ in seed_statements(m, "generic"):
        print(stmt + ";")
    return 0


def cmd_list(args):
    m = load_matrix(args.matrix)
    for t in expand(m):
        print(f"{t['id']:60} {t['role']:22} {t['object']:22} {expectation_text(t)}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Prove data segregation by querying as each role.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--matrix", required=True)
    r.add_argument("--seed", action="store_true")
    r.add_argument("--db")
    r.add_argument("--junit", default="access-policy-junit.xml")
    r.add_argument("--evidence", default="access-policy-evidence.md")
    for name in ("seed-sql", "list"):
        p = sub.add_parser(name)
        p.add_argument("--matrix", required=True)
    args = ap.parse_args(argv)
    try:
        return {"run": cmd_run, "seed-sql": cmd_seed_sql, "list": cmd_list}[args.cmd](args)
    except MatrixError as e:
        sys.stderr.write(f"access_policy_test: {e}\n")
        return 2
    except sqlite3.Error as e:
        sys.stderr.write(f"access_policy_test: sqlite setup failed: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
