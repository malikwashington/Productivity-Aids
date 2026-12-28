#!/usr/bin/env python3
"""param_template.py - render a SQL template whose optional filters are self-cancelling groups.

Answers "what is the exact SQL for this report with these parameters?". A report migrated from a
prompt-driven BI tool carries one parenthesised group per prompt:

    WHERE ( :p_status IS NULL OR g.status = :p_status )
      AND ( :p_region IS NULL OR g.region = :p_region )

Rendering it is mechanical and therefore worth doing mechanically:
  1. parameter given     -> the group becomes its own predicate   `g.status = :p_status`
  2. parameter not given -> the group goes, and so does the AND that joined it
  3. no groups left      -> the WHERE goes too

Done by hand, step 2 is where a stray AND or an orphaned WHERE gets left behind; done by a model,
the template drifts a little every time. Neither is a risk worth running on a report that is
supposed to return the same numbers every month.

Two output modes:
    named    (default) keeps the :p_name markers in the SQL and returns the values to bind.
             Nothing is interpolated, so nothing can be injected.
    literal  writes the values into the SQL. Needed when the driver cannot bind, or when the exact
             text has to be hashed or shown. Only use it for values already checked against an
             allowed list (see report_contract.py beside this file).

Usage:
    python param_template.py --template rpt-001.sql --values '{"p_order_status":"Shipped"}'
    python param_template.py --template rpt-001.sql --values @values.json --mode literal \\
                             --types '{"p_ship_date":"DATE"}'
    python param_template.py --template rpt-001.sql --list

Library use:
    from param_template import render, groups, TemplateError
    out = render(template, {"p_order_status": "Shipped"})
    out.sql        # the rendered statement
    out.bound      # {"p_order_status": "Shipped"}  -> pass as statement parameters (named mode)
    out.dropped    # ("p_region",)                  -> the filters that did not apply

Exit codes: 0 rendered, 1 nothing to render / bad values, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# fromisoformat reads far more on 3.11+ (20270101, week dates, ...) than on 3.9, the kit's
# minimum; only these shapes are parsed, so a value means the same on every interpreter.
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ISO_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}(?::[0-9]{2}(?::[0-9]{2}(?:\.(?:[0-9]{3}|[0-9]{6}))?)?)?"
    r"(?:[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{6})?)?)?)?")

GROUP_RE = re.compile(r"^\s*:(\w+)\s+IS\s+NULL\s+OR\s+(.+?)\s*$", re.IGNORECASE | re.DOTALL)
CONNECTOR_BEFORE = re.compile(r"(?:\b(AND|OR)\b)\s*$", re.IGNORECASE)
CONNECTOR_AFTER = re.compile(r"^\s*\b(AND|OR)\b", re.IGNORECASE)
CLAUSE_END = re.compile(
    r"\b(GROUP\s+BY|ORDER\s+BY|HAVING|QUALIFY|WINDOW|LIMIT|OFFSET|UNION|INTERSECT|EXCEPT|FETCH)\b",
    re.IGNORECASE)
PREDICATE_CLAUSE_RE = re.compile(r"\b(WHERE|HAVING|QUALIFY)\b", re.IGNORECASE)
STRING_TYPES = ("STRING", "VARCHAR", "CHAR", "TEXT")
INT_TYPES = ("INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "LONG")
NUM_TYPES = ("DECIMAL", "NUMERIC", "DOUBLE", "FLOAT", "REAL")


class TemplateError(Exception):
    """A template or a value that cannot be rendered, with a message safe to show the caller."""


@dataclass(frozen=True)
class Group:
    param: str
    predicate: str      # the text after "OR", with the markers still in it
    start: int
    end: int


@dataclass(frozen=True)
class Rendered:
    sql: str
    bound: dict
    kept: tuple
    dropped: tuple


def _mask(sql: str) -> str:
    """A copy with string literals and comments blanked, so scanning never trips over their contents."""
    out, i, n = list(sql), 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            quote, start = ch, i
            i += 1
            while i < n:
                if sql[i] == "\\" and quote == "'" and i + 1 < n:
                    i += 2
                    continue
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            for j in range(start, min(i, n)):
                if sql[j] != "\n":
                    out[j] = " "
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            end = n if end == -1 else end + 2
            for j in range(i, end):
                if sql[j] != "\n":
                    out[j] = " "
            i = end
            continue
        i += 1
    return "".join(out)


def _spans(masked: str) -> list:
    """Balanced ( ) spans, outermost first."""
    stack, found = [], []
    for i, ch in enumerate(masked):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            found.append((stack.pop(), i + 1))
    return sorted(found)


def groups(template: str) -> list:
    """Every ( :p_x IS NULL OR <predicate> ) group, left to right, never nested in another group."""
    masked = _mask(template)
    out = []
    for start, end in _spans(masked):
        if any(start >= s and end <= e for s, e in ((g.start, g.end) for g in out)):
            continue                                    # already inside a group we took
        match = GROUP_RE.match(masked[start + 1:end - 1])
        if not match:
            continue
        inner = template[start + 1:end - 1]
        real = GROUP_RE.match(inner)
        param = (real or match).group(1)
        predicate = (real or match).group(2)
        out.append(Group(param=param, predicate=predicate.strip(), start=start, end=end))
    return out


def _base_type(declared: str) -> str:
    return re.split(r"[(<]", str(declared).strip().upper(), maxsplit=1)[0]


def literal(value, declared: str = "STRING") -> str:
    """A SQL literal for an already-validated value. Refuses anything it cannot write safely."""
    base = _base_type(declared)
    if value is None:
        return "NULL"
    if isinstance(value, bool) or base in ("BOOLEAN", "BOOL"):
        truth = value if isinstance(value, bool) else str(value).strip().lower() == "true"
        return "TRUE" if truth else "FALSE"
    if base in INT_TYPES:
        try:
            return str(int(str(value)))
        except ValueError:
            raise TemplateError(f"{value!r} is not an {base}.")
    if base in NUM_TYPES:
        try:
            return repr(float(str(value)))
        except ValueError:
            raise TemplateError(f"{value!r} is not a {base}.")
    if base == "DATE":
        try:
            if not ISO_DATE.fullmatch(str(value)):
                raise ValueError(value)
            return f"DATE '{dt.date.fromisoformat(str(value)).isoformat()}'"
        except ValueError:
            raise TemplateError(f"{value!r} is not a DATE (use YYYY-MM-DD).")
    if base in ("TIMESTAMP", "DATETIME", "TIMESTAMP_NTZ"):
        try:
            text = str(value).replace("Z", "+00:00")
            if not ISO_TIMESTAMP.fullmatch(text):
                raise ValueError(value)
            stamp = dt.datetime.fromisoformat(text)
        except ValueError:
            raise TemplateError(f"{value!r} is not a TIMESTAMP.")
        return f"TIMESTAMP '{stamp.isoformat(sep=' ')}'"
    text = str(value)
    if any(ch in text for ch in ("\x00", "\n", "\r")):
        raise TemplateError("A string value may not contain a newline or a null byte.")
    if base not in STRING_TYPES:
        raise TemplateError(f"Unknown type {declared!r}; declare one of STRING, INT, DECIMAL, DATE, "
                            f"TIMESTAMP, BOOLEAN.")
    return "'" + text.replace("'", "''") + "'"


def _drop_range(template: str, masked: str, group: Group, floor: int) -> tuple:
    """The span to cut for a dropped group, taking the AND that joined it with it."""
    before = CONNECTOR_BEFORE.search(masked[floor:group.start])
    if before is not None:
        return floor + before.start(), group.end
    after = CONNECTOR_AFTER.match(masked[group.end:])
    if after is not None:
        return group.start, group.end + after.end()
    return group.start, group.end


def _tidy(sql: str) -> str:
    sql = re.sub(r"[ \t]+\n", "\n", sql)
    sql = re.sub(r"\n[ \t]*\n+", "\n", sql)        # lines a dropped group left empty
    sql = re.sub(r"\b(WHERE|HAVING|QUALIFY)\b[ \t]{2,}", r"\1 ", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\(\s+\)", "()", sql)
    return sql.strip() + "\n" if sql.strip() else ""


def _body_end(masked: str, after: int) -> int:
    """Length of a predicate clause's body starting at `after`: up to the next clause keyword, or the
    ) that closes the enclosing query, or the end of the statement."""
    rest = masked[after:]
    stop = CLAUSE_END.search(rest)
    limit = stop.start() if stop else len(rest)
    depth = 0
    for i, ch in enumerate(rest[:limit]):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return i
            depth -= 1
    return limit


def _strip_empty_predicates(sql: str) -> str:
    """Remove a WHERE / HAVING / QUALIFY that no longer has a predicate under it, until none are left."""
    while True:
        masked = _mask(sql)
        for match in reversed(list(PREDICATE_CLAUSE_RE.finditer(masked))):
            length = _body_end(masked, match.end())
            if sql[match.end():match.end() + length].strip() == "":
                sql = sql[:match.start()] + sql[match.end() + length:]
                break
        else:
            return sql


def render(template: str, values: dict | None = None, *, mode: str = "named",
           types: dict | None = None, strict: bool = True) -> Rendered:
    if mode not in ("named", "literal"):
        raise TemplateError("mode must be 'named' or 'literal'.")
    if not isinstance(template, str) or not template.strip():
        raise TemplateError("The template is empty.")
    values = {k: v for k, v in (values or {}).items()}
    types = types or {}
    found = groups(template)
    if not found:
        raise TemplateError("No ( :p_x IS NULL OR ... ) groups in this template. Check the markers, "
                            "or run the statement as it stands.")
    known = {g.param for g in found}
    unknown = sorted(set(values) - known)
    if unknown and strict:
        raise TemplateError(f"The template has no group for: {', '.join(unknown)}. It takes: "
                            f"{', '.join(sorted(known))}.")

    masked = _mask(template)
    edits, kept, dropped, bound = [], [], [], {}
    floor = 0
    for group in found:
        value = values.get(group.param)
        if value is None:
            start, end = _drop_range(template, masked, group, floor)
            edits.append((start, end, ""))
            dropped.append(group.param)
            # A forward-claimed AND belongs to this cut; the next group must not claim it again.
            floor = max(group.end, end)
        else:
            predicate = group.predicate
            if mode == "literal":
                text = literal(value, types.get(group.param, "STRING"))
                # Whole name only: `:p_region` must not match inside `:p_region_code`.
                predicate = re.sub(rf":{re.escape(group.param)}\b", lambda _m: text, predicate)
            else:
                bound[group.param] = value
            edits.append((group.start, group.end, predicate))
            kept.append(group.param)
            floor = group.end

    out = template
    for start, end, replacement in sorted(edits, reverse=True):
        out = out[:start] + replacement + out[end:]
    out = _tidy(_strip_empty_predicates(out))
    if not out:
        raise TemplateError("Rendering left nothing; check the template.")
    return Rendered(sql=out, bound=bound, kept=tuple(kept), dropped=tuple(dropped))


def _read_json_arg(raw: str, what: str):
    if raw is None:
        return None
    if raw.startswith("@"):
        path = Path(raw[1:])
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except OSError as e:
            raise SystemExit(f"{what} file {path} could not be read ({e}).")
        except ValueError as e:
            raise SystemExit(f"{what} file {path} is not valid JSON ({e}).")
    try:
        return json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"{what} must be JSON, or @file.json ({e}).")


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", required=True, help="the SQL template file")
    ap.add_argument("--values", help='JSON, or @file.json: {"p_order_status": "Shipped"}')
    ap.add_argument("--types", help='JSON, or @file.json: {"p_ship_date": "DATE"} (literal mode)')
    ap.add_argument("--mode", choices=("named", "literal"), default="named")
    ap.add_argument("--list", action="store_true", help="list the template's parameter groups and stop")
    ap.add_argument("--allow-unknown", action="store_true",
                    help="ignore values with no group instead of refusing")
    args = ap.parse_args(argv)

    try:
        template = Path(args.template).read_text(encoding="utf-8")
    except OSError as e:
        raise SystemExit(f"template {args.template} could not be read ({e}).")

    if args.list:
        found = groups(template)
        if not found:
            print("no parameter groups found")
            return 1
        for group in found:
            print(f"{group.param:<28} {group.predicate}")
        return 0

    try:
        out = render(template,
                     _read_json_arg(args.values, "--values") or {},
                     mode=args.mode,
                     types=_read_json_arg(args.types, "--types") or {},
                     strict=not args.allow_unknown)
    except TemplateError as e:
        print(f"REFUSED  {e}", file=sys.stderr)
        return 1
    print(out.sql, end="")
    note = f"-- kept: {', '.join(out.kept) or 'none'}; dropped: {', '.join(out.dropped) or 'none'}"
    if out.bound:
        note += f"; bind: {json.dumps(out.bound, default=str)}"
    print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
