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

Every other value rule is the same formula as column-actions' Python rule over the dialect's keyed
hex: `fake` (with column-actions' name tables), generalize `year`/`month` (searched anywhere in the
value), `zip3`, `prefix`, `bucket`, `date_shift`, `null` and `redact`; NULL and '' come back
unchanged. Where SQL cannot match Python it fails closed or refuses, never diverges silently:
    preserve, fake kind digits   format-preserving, no SQL form: refused (exit 2), naming the column
    generalize year/month        a value with any non-ASCII character becomes NULL (Python's word
                                 boundary counts non-ASCII letters and digits; the SQL one cannot)
    unclassified rule            the SQL copies columns the plan does not name unchanged, so a
                                 plan whose policy masks unclassified columns is refused (exit 2)
    date_shift                   only a YYYY-MM-DD date (1- or 2-digit month and day, as Python reads
                                 it) is shifted; anything else, timestamps included, becomes NULL
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _kitpath import resolve  # noqa: E402

sys.path.insert(0, str(resolve("column-actions", start=Path(__file__).resolve().parent)))
from column_actions.actions import FAKE_FIRST, FAKE_LAST  # noqa: E402

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SPAN_DEFAULT = 30
# Python's \b(\d{4})-(\d{1,2}) and \b(\d{4})\b in POSIX form; the leading group stands for \b.
YEAR_MONTH = "(^|[^A-Za-z0-9_])[0-9]{4}-[0-9]{1,2}"
YEAR_ONLY = "(^|[^A-Za-z0-9_])[0-9]{4}([^A-Za-z0-9_]|$)"
ISO_DATE = "^[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}$"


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
    rest = plan.get("unclassified")
    if rest:
        raise GenError(f"{path}: the policy's unclassified dev_copy rule is {rest['strategy']}, but the SQL copies "
                       f"every column the plan does not name unchanged (it never sees the table's columns); "
                       f"use mask_clone.py run, which reads each table's columns and applies the rule to every "
                       f"column the plan does not name")
    return plan


def by_table(plan: dict) -> dict:
    """Entries per table. A `keep` entry needs no SQL and is left out."""
    out = {}
    for e in plan["entries"]:
        if e["strategy"] != "keep":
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
        """A number as text (bucket bounds, the fake phone digits)."""
        return f"CAST({x} AS VARCHAR)"

    def as_text(self, x: str) -> str:
        """Any value as text, for the empty-value test."""
        return f"CAST({x} AS VARCHAR)"

    def substr(self, s: str, start: int, n: int) -> str:
        return f"SUBSTR({s}, {start}, {n})"

    def lpad(self, s: str, n: int, ch: str) -> str:
        return f"LPAD({s}, {n}, {lit(ch)})"

    def regex_substr(self, val: str, pattern: str) -> str:
        """The first match of a POSIX pattern in `val` as text; NULL or '' when there is none."""
        raise NotImplementedError

    def is_ascii(self, x: str) -> str:
        """True when the text `x` holds only ASCII characters (one byte each in UTF-8)."""
        return f"(OCTET_LENGTH({x}) = CHAR_LENGTH({x}))"


def _pick(index_sql: str, names: list) -> str:
    """CASE over a 0-based index into a fixed list of names."""
    whens = " ".join(f"WHEN {i} THEN {lit(n)}" for i, n in enumerate(names))
    return f"(CASE {index_sql} {whens} END)"


def _rule(entry: dict, val: str, key_col: str, d: Dialect) -> str:
    """The masked value of a non-empty `val`."""
    s, p, label = entry["strategy"], entry.get("params") or {}, entry.get("label") or "TOKEN"
    where = f"{entry.get('table')}.{entry.get('column')}"
    if s == "null":
        return "NULL"
    if s == "redact":
        return lit(p.get("text", "[REDACTED]"))
    if s == "preserve":
        raise GenError(f"{where}: preserve is format-preserving and has no SQL form; mask this column "
                       f"with mask_clone.py run, or give its class another dev_copy rule")
    if s == "hmac":
        up = label.upper()
        return f"{lit(up + '_')} || {d.left(d.keyed_hex(up, val), 12)}"
    if s == "fake":
        kind = p.get("kind", "text")
        h = d.keyed_hex("FAKE_" + label, val)
        if kind == "email":
            return f"'user.' || {d.left(h, 8)} || '@example.com'"
        if kind == "phone":
            n = d.to_text(f"MOD({d.hex8_to_int(d.left(h, 4))}, 100)")
            return f"'555-01' || {d.lpad(n, 2, '0')}"
        if kind == "name":
            first = _pick(f"MOD({d.hex8_to_int(d.left(h, 4))}, {len(FAKE_FIRST)})", FAKE_FIRST)
            last = _pick(f"MOD({d.hex8_to_int(d.substr(h, 5, 4))}, {len(FAKE_LAST)})", FAKE_LAST)
            return f"{first} || ' ' || {last}"
        if kind == "digits":
            raise GenError(f"{where}: fake kind digits is format-preserving and has no SQL form; "
                           f"mask this column with mask_clone.py run, or give it another kind")
        return f"{lit(label.lower() + '_')} || {d.left(h, 10)}"
    if s == "date_shift":
        span = int(p.get("span_days", SPAN_DEFAULT))
        m = f"MOD({d.hex8_to_int(d.left(d.keyed_hex('DATESHIFT', key_col), 8))}, {2 * span})"
        days = f"(CASE WHEN {m} < {span} THEN {m} - {span} ELSE {m} - {span - 1} END)"
        iso = f"NULLIF({d.regex_substr(val, ISO_DATE)}, '')"
        return f"(CASE WHEN {iso} IS NULL THEN NULL ELSE {d.add_days(val, days)} END)"
    if s == "generalize":
        how, n = p.get("how"), int(p.get("n", 3))

        def rx(x, pattern):
            return f"NULLIF({d.regex_substr(x, pattern)}, '')"
        if how in ("year", "month"):
            ym = rx(val, YEAR_MONTH)
            year = rx(ym, "[0-9]{4}")
            if how == "month":
                out = f"{year} || '-' || {d.lpad(rx(ym, '[0-9]{1,2}$'), 2, '0')}"
            else:
                out = f"COALESCE({year}, {rx(rx(val, YEAR_ONLY), '[0-9]{4}')})"
            return f"(CASE WHEN {d.is_ascii(d.as_text(val))} THEN {out} END)"
        if how == "zip3":
            return d.left(f"TRIM({d.as_text(val)})", 3)
        if how == "prefix":
            return d.left(val, n)
        if how == "bucket":
            low = f"{d.floor(f'{d.to_number(val)} / {n}')} * {n}"
            return f"{d.to_text(low)} || '-' || {d.to_text(f'{low} + {n - 1}')}"
    raise GenError(f"{where}: cannot express action {s!r} / params {p!r} in SQL")


def expression(entry: dict, val: str, key_col: str, d: Dialect) -> str:
    """SQL expression that masks `val` per the plan entry. `key_col` feeds date_shift. NULL and ''
    come back unchanged, as column-actions' apply returns them."""
    return (f"CASE WHEN {val} IS NULL THEN NULL WHEN {d.as_text(val)} = '' THEN '' "
            f"ELSE {_rule(entry, val, key_col, d)} END")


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
