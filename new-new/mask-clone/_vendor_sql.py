"""_vendor_sql.py - shared plumbing for the vendor SQL generators in snowflake/, databricks/,
postgres/ and redshift/. Each generator turns a mask-clone plan.json into SQL text. Nothing here
connects to anything or executes anything: review the SQL, then run it with the approved client.

The key never appears in generated SQL. Each dialect reads it at run time from somewhere the
operator sets out of band:
    postgres    current_setting('mask.key')          (SET mask.key in the session, never in a file)
    snowflake   <schema>.MASK_SALT()                   (a SECURE function owned by the masking admin)
    databricks  secret('<scope>', '<key>')             (a secret scope)
    redshift    <schema>.f_mask_salt()                 (a UDF owned by the masking admin)

Only postgres has a real HMAC in SQL (pgcrypto), and its expressions reproduce the Python tokens
exactly (same label, separator and truncation), so a table masked in-warehouse joins to one masked
by mask_clone.py run. The other dialects hash salt||value with SHA-256: one-way and keyed by the
salt, but the tokens differ from the Python ones. Do not mix the two paths within one dataset.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SPAN_DEFAULT = 30


class GenError(Exception):
    pass


def ident(name: str) -> str:
    """Accept a plain identifier only; generated DDL never quotes its way around a bad name."""
    for part in str(name).split("."):
        if not IDENT.match(part):
            raise GenError(f"refusing unsafe identifier {name!r}")
    return str(name)


def lit(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def load_plan(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as e:
        raise GenError(f"{path}: {e}")
    if plan.get("gaps"):
        raise GenError(f"{path} has {len(plan['gaps'])} gap(s); resolve them before generating SQL")
    if not isinstance(plan.get("entries"), list):
        raise GenError(f"{path}: no entries; run mask_clone.py plan --out first")
    return plan


def by_table(plan: dict) -> dict:
    out = {}
    for e in plan["entries"]:
        out.setdefault(ident(e["table"]), []).append(e)
    return out


class Dialect:
    """Expression building blocks. Subclasses override the vendor-specific pieces."""
    name = "generic"

    def keyed_hex(self, label: str, val: str) -> str:      # 64 hex chars
        raise NotImplementedError

    def left(self, s: str, n: int) -> str:
        return f"LEFT({s}, {n})"

    def hex8_to_int(self, h: str) -> str:
        raise NotImplementedError

    def add_days(self, val: str, days: str) -> str:
        raise NotImplementedError

    def to_number(self, val: str) -> str:
        raise NotImplementedError

    def floor(self, x: str) -> str:
        return f"FLOOR({x})"

    def to_text(self, x: str) -> str:
        return f"CAST({x} AS VARCHAR)"


def expression(entry: dict, val: str, key_col: str, d: Dialect) -> str:
    """SQL expression that masks `val` per the plan entry. `key_col` feeds date_shift."""
    s, p, label = entry["strategy"], entry.get("params") or {}, entry.get("label", "TOKEN").upper()
    if s == "null":
        return "NULL"
    if s == "redact":
        return lit(p.get("text", "[REDACTED]"))
    if s in ("hmac", "format_preserving"):
        # format_preserving has no faithful in-warehouse form; hashing is the safe fallback.
        return f"{lit(label + '_')} || {d.left(d.keyed_hex(label, val), 12)}"
    if s == "synth":
        h = d.keyed_hex("SYNTH" + label, val)
        kind = str(p.get("kind") or "").lower()
        if kind == "email":
            return f"'user_' || {d.left(h, 8)} || '@example.com'"
        if kind == "name":
            return f"'Person ' || UPPER({d.left(h, 6)})"
        return f"'SYN_' || {d.left(h, 10)}"
    if s == "date_shift":
        span = int(p.get("span_days", SPAN_DEFAULT))
        m = f"MOD({d.hex8_to_int(d.left(d.keyed_hex('DATESHIFT', key_col), 8))}, {2 * span})"
        days = f"(CASE WHEN {m} < {span} THEN {m} - {span} ELSE {m} - {span - 1} END)"
        return d.add_days(val, days)
    if s == "generalize":
        rule = str(p.get("rule", ""))
        if rule == "year":
            return d.left(val, 4)
        if rule == "month":
            return d.left(val, 7)
        if rule == "zip3":
            return d.left(val, 3)
        kind, _, n = rule.partition(":")
        if kind == "prefix":
            return d.left(val, int(n))
        if kind == "bucket":
            n = int(n)
            low = f"{d.floor(f'{d.to_number(val)} / {n}')} * {n}"
            return f"{d.to_text(low)} || '-' || {d.to_text(f'{low} + {n - 1}')}"
    raise GenError(f"cannot express strategy {s!r} / params {p!r} in SQL")


def common_args(description: str) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--plan", required=True, help="plan.json from mask_clone.py plan --out")
    ap.add_argument("--tables", help="comma list of every table to copy (default: tables in the plan)")
    ap.add_argument("--tenant-filter", help="comma list of tenant values to keep")
    ap.add_argument("--out", help="write the SQL here instead of stdout")
    return ap


def tables_of(plan: dict, arg: str | None) -> list:
    if arg:
        return [ident(t.strip()) for t in arg.split(",") if t.strip()]
    return sorted(by_table(plan))


def tenants_of(arg: str | None):
    if not arg:
        return None
    return [t.strip() for t in arg.split(",") if t.strip()]


def emit(sql: str, out: str | None) -> int:
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(sql)
        print(f"wrote {out}")
    else:
        sys.stdout.write(sql)
    return 0


def run(main_fn, argv=None) -> int:
    try:
        return main_fn(argv)
    except GenError as e:
        sys.stderr.write(f"error: {e}\n")
        return 2
