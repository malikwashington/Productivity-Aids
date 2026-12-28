#!/usr/bin/env python3
"""report_contract.py - a report definition that states its own allowed inputs, and the validator for it.

Answers "may this report be run with these inputs, and what is the answer's basis?". A registry that
lists only a report's name and view cannot refuse a bad filter, cannot refuse a report that is not fit
to run, and cannot tell a certified answer from an ad-hoc one. This adds the missing half: every
parameter carries its allowed values, every filter is approved in advance with its operators, every
column carries its business label, and every report carries a status and a runnable flag.

Two jobs:
  validate - the registry is self-consistent (a parameter points at a real column, an allowed value
             matches its declared type, a blocked report is not also runnable, a certified report has
             no missing columns).
  resolve  - a request is admissible against one report, and is labelled:
               certified        status certified, only parameters and approved filters
               governed         status draft, only parameters and approved filters
               ad hoc: variant  the same report with fewer columns than it declares
             Anything else is refused rather than labelled.

Usage:
    python report_contract.py validate --registry reports.json
    python report_contract.py describe --registry reports.json RPT-001
    python report_contract.py check    --registry reports.json RPT-001 \\
                                       --params '{"p_order_status":"Shipped"}' \\
                                       --filters '{"region":"EU"}' [--columns a,b]

Library use:
    from report_contract import load, ContractError
    registry = load("reports.json")
    problems = registry.validate()                      # [] when clean
    binding  = registry.get("RPT-001").resolve(params={"p_order_status": "Shipped"})
    binding.basis            # "governed"
    binding.parameters       # {"p_order_status": ("order_status", "Shipped")}
    binding.named            # {"p_status": "Approved"}  -> pass as statement parameters, never pasted

Registry shape: see reports.example.json. Values are validated, never interpolated: resolve()
returns them for the driver to bind. Exit codes: 0 clean, 1 problems found, 2 bad input (including a column named twice in --columns).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# fromisoformat reads far more on 3.11+ (20270101, week dates, ...) than on 3.9, the kit's
# minimum; only these shapes are parsed, so a value means the same on every interpreter.
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ISO_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}(?::[0-9]{2}(?::[0-9]{2}(?:\.(?:[0-9]{3}|[0-9]{6}))?)?)?"
    r"(?:[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{6})?)?)?)?")

STATUSES = ("draft", "certified", "blocked")
OPERATORS = ("=", "!=", "<>", ">", ">=", "<", "<=", "IN", "NOT IN", "LIKE", "BETWEEN", "IS NULL")
STRING_TYPES = ("STRING", "VARCHAR", "CHAR", "TEXT")
INT_TYPES = ("INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "LONG")
NUM_TYPES = ("DECIMAL", "NUMERIC", "DOUBLE", "FLOAT", "REAL")
DATE_TYPES = ("DATE",)
TS_TYPES = ("TIMESTAMP", "DATETIME", "TIMESTAMP_NTZ")
BOOL_TYPES = ("BOOLEAN", "BOOL")
ALL_TYPES = STRING_TYPES + INT_TYPES + NUM_TYPES + DATE_TYPES + TS_TYPES + BOOL_TYPES
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ContractError(Exception):
    """A refused request, with a message that is safe to return to the caller."""


class DuplicateColumn(ContractError):
    """The request names a column twice; malformed input, never labelled."""


@dataclass
class Problem:
    severity: str   # "error" | "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity.upper():7} {self.where}: {self.message}"


@dataclass
class Binding:
    report_id: str
    object: str
    basis: str
    parameters: dict = field(default_factory=dict)   # name -> (column, value)
    filters: tuple = ()                              # (column, operator, value)
    columns: tuple = ()

    @property
    def named(self) -> dict:
        """Parameter values to bind by name; filters are returned separately, already checked."""
        return {name: value for name, (_col, value) in self.parameters.items()}


def _base_type(declared: str) -> str:
    return re.split(r"[(<]", str(declared).strip().upper(), maxsplit=1)[0]


# Documented aliases of one type; anything else, including neighbours in the same family, is a different type.
TYPE_ALIASES = {"INTEGER": "INT", "LONG": "BIGINT", "SHORT": "SMALLINT", "BYTE": "TINYINT",
                "VARCHAR": "STRING", "CHAR": "STRING", "TEXT": "STRING", "BOOL": "BOOLEAN",
                "NUMERIC": "DECIMAL", "DEC": "DECIMAL", "REAL": "FLOAT", "DATETIME": "TIMESTAMP"}


def same_type(a: str, b: str) -> bool:
    """True when two type names are the same type or aliases of it (BIGINT/LONG, VARCHAR/STRING); DECIMAL and
    DOUBLE, or INT and BIGINT, differ. An unknown name matches only itself."""
    x, y = _base_type(a), _base_type(b)
    return TYPE_ALIASES.get(x, x) == TYPE_ALIASES.get(y, y)


def _type_ok(value, declared: str) -> bool:
    base = _base_type(declared)
    if isinstance(value, bool):
        return base in BOOL_TYPES
    if base in BOOL_TYPES:
        return isinstance(value, bool) or str(value).lower() in ("true", "false")
    if base in INT_TYPES:
        if isinstance(value, int):
            return True
        try:
            int(str(value))
            return True
        except ValueError:
            return False
    if base in NUM_TYPES:
        if isinstance(value, (int, float)):
            return True
        try:
            float(str(value))
            return True
        except ValueError:
            return False
    if base in DATE_TYPES:
        try:
            if not ISO_DATE.fullmatch(str(value)):
                return False
            dt.date.fromisoformat(str(value))
            return True
        except ValueError:
            return False
    if base in TS_TYPES:
        try:
            text = str(value).replace("Z", "+00:00")
            if not ISO_TIMESTAMP.fullmatch(text):
                return False
            dt.datetime.fromisoformat(text)
            return True
        except ValueError:
            return False
    return isinstance(value, str)


@dataclass
class Report:
    raw: dict

    @property
    def id(self) -> str:
        return str(self.raw.get("id", ""))

    @property
    def name(self) -> str:
        return str(self.raw.get("name", "") or self.id)

    @property
    def status(self) -> str:
        return str(self.raw.get("status", "draft")).lower()

    @property
    def runnable(self) -> bool:
        return bool(self.raw.get("runnable", self.status != "blocked"))

    @property
    def object(self) -> str:
        return str(self.raw.get("object") or self.raw.get("output") or "")

    @property
    def columns(self) -> list:
        return list(self.raw.get("columns") or [])

    @property
    def column_names(self) -> list:
        return [str(c.get("name")) for c in self.columns if c.get("name")]

    @property
    def parameters(self) -> list:
        return list(self.raw.get("parameters") or [])

    @property
    def approved_filters(self) -> list:
        return list(self.raw.get("approved_filters") or [])

    def column(self, name: str) -> dict | None:
        for col in self.columns:
            if str(col.get("name")) == name:
                return col
        return None

    def parameter(self, name: str) -> dict | None:
        for param in self.parameters:
            if str(param.get("name")) == name:
                return param
        return None

    def filter_for(self, key: str) -> dict | None:
        for flt in self.approved_filters:
            if str(flt.get("filter_id")) == key or str(flt.get("column")) == key:
                return flt
        return None

    # ---------- validate ----------

    def validate(self) -> list:
        out, where = [], f"report {self.id or '<no id>'}"

        def err(msg):
            out.append(Problem("error", where, msg))

        def warn(msg):
            out.append(Problem("warning", where, msg))

        if not self.id or not ID_RE.match(self.id):
            err("id must be present and look like RPT-001")
        if not self.raw.get("name"):
            warn("no name; the id will be shown instead")
        if self.status not in STATUSES:
            err(f"status {self.status!r} is not one of {', '.join(STATUSES)}")
        if self.status == "blocked" and self.runnable:
            err("a blocked report must not be runnable; set runnable false and give blocked_reason")
        if self.status == "blocked" and not self.raw.get("blocked_reason"):
            warn("blocked with no blocked_reason; the caller cannot be told why")
        if self.runnable and not self.object:
            err("runnable with no object to read")
        missing = [str(m) for m in (self.raw.get("missing_columns") or [])]
        if self.status == "certified" and missing:
            err(f"certified but still missing column(s): {', '.join(missing)}")
        if not self.raw.get("source_views") and self.runnable:
            warn("no source_views; lineage for this report cannot be traced from the registry")

        if not self.columns:
            err("no columns declared; a caller cannot know what it will get back")
        seen = set()
        for col in self.columns:
            name = str(col.get("name", ""))
            if not name or not NAME_RE.match(name):
                err(f"column name {name!r} is missing or not an identifier")
            if name in seen:
                err(f"column {name} is declared twice")
            seen.add(name)
            if name in missing:
                err(f"column {name} is declared and also listed in missing_columns")
            if not col.get("type"):
                warn(f"column {name} has no type")
            elif _base_type(col["type"]) not in ALL_TYPES:
                warn(f"column {name} has unknown type {col['type']}")
            if not col.get("label"):
                warn(f"column {name} has no business label; headings will show the raw name")

        pnames = set()
        for param in self.parameters:
            name = str(param.get("name", ""))
            if not name or not NAME_RE.match(name):
                err(f"parameter name {name!r} is missing or not an identifier")
            if name in pnames:
                err(f"parameter {name} is declared twice")
            pnames.add(name)
            declared = param.get("type") or "STRING"
            if _base_type(declared) not in ALL_TYPES:
                warn(f"parameter {name} has unknown type {declared}")
            col = param.get("column")
            if col and col not in seen:
                err(f"parameter {name} filters column {col}, which the report does not return")
            if col:
                target = self.column(col) or {}
                if target.get("type") and _base_type(target["type"]) != _base_type(declared):
                    warn(f"parameter {name} is {declared} but column {col} is {target['type']}")
            allowed = param.get("allowed")
            if allowed is None:
                warn(f"parameter {name} has no allowed list; any value will be accepted")
            else:
                if not isinstance(allowed, list):
                    err(f"parameter {name}: allowed must be a list")
                else:
                    if len(set(map(str, allowed))) != len(allowed):
                        warn(f"parameter {name}: allowed has duplicates")
                    for value in allowed:
                        if not _type_ok(value, declared):
                            err(f"parameter {name}: allowed value {value!r} is not {declared}")
            default = param.get("default")
            if default is not None:
                if not _type_ok(default, declared):
                    err(f"parameter {name}: default {default!r} is not {declared}")
                elif isinstance(allowed, list) and allowed and str(default) not in set(map(str, allowed)):
                    err(f"parameter {name}: default {default!r} is not in its allowed list")
            if param.get("required") and default is not None:
                warn(f"parameter {name} is required, so its default can never apply")

        fids = set()
        for flt in self.approved_filters:
            fid = str(flt.get("filter_id", ""))
            if not fid:
                err("an approved filter has no filter_id")
            if fid in fids:
                err(f"filter_id {fid} is declared twice")
            fids.add(fid)
            col = str(flt.get("column", ""))
            if not col:
                err(f"filter {fid} has no column")
            elif col not in seen:
                err(f"filter {fid} filters column {col}, which the report does not return")
            declared = flt.get("data_type") or (self.column(col) or {}).get("type") or "STRING"
            if _base_type(declared) not in ALL_TYPES:
                warn(f"filter {fid} has unknown data_type {declared}")
            target = self.column(col) or {}
            if target.get("type") and flt.get("data_type") and \
                    _base_type(target["type"]) != _base_type(flt["data_type"]):
                err(f"filter {fid} declares {flt['data_type']} but column {col} is {target['type']}")
            ops = flt.get("operators") or "="
            ops = [ops] if isinstance(ops, str) else list(ops)
            for op in ops:
                if str(op).strip().upper() not in [o.upper() for o in OPERATORS]:
                    err(f"filter {fid}: operator {op!r} is not one of {', '.join(OPERATORS)}")
            allowed = flt.get("allowed")
            if isinstance(allowed, list):
                for value in allowed:
                    if not _type_ok(value, declared):
                        err(f"filter {fid}: allowed value {value!r} is not {declared}")
            elif allowed is not None:
                err(f"filter {fid}: allowed must be a list (use [] to mean any value)")
            if not flt.get("source"):
                warn(f"filter {fid} has no source; where it was approved is unrecorded")
        return out

    # ---------- resolve ----------

    def resolve(self, params: dict | None = None, filters=None, columns=None) -> Binding:
        if self.status == "blocked" or not self.runnable:
            reason = self.raw.get("blocked_reason") or "it is not marked runnable"
            raise ContractError(f"Report {self.id} cannot be run: {reason}")
        if self.status not in STATUSES:
            raise ContractError(f"Report {self.id} has an unknown status {self.status!r}.")

        params = dict(params or {})
        resolved = {}
        for name, value in params.items():
            param = self.parameter(name)
            if param is None:
                known = ", ".join(str(p.get("name")) for p in self.parameters) or "none"
                raise ContractError(f"Report {self.id} has no parameter {name!r}. It takes: {known}.")
            if value is None:
                continue
            declared = param.get("type") or "STRING"
            if not _type_ok(value, declared):
                raise ContractError(f"Parameter {name} expects {declared}; {value!r} is not.")
            allowed = param.get("allowed")
            if isinstance(allowed, list) and allowed and str(value) not in set(map(str, allowed)):
                raise ContractError(
                    f"{value!r} is not an allowed value for {name}. Allowed: "
                    f"{', '.join(map(str, allowed[:20]))}{' ...' if len(allowed) > 20 else ''}.")
            resolved[name] = (str(param.get("column") or name), value)
        for param in self.parameters:
            name = str(param.get("name"))
            if name in resolved:
                continue
            if param.get("default") is not None:
                resolved[name] = (str(param.get("column") or name), param["default"])
            elif param.get("required"):
                raise ContractError(f"Report {self.id} needs parameter {name} "
                                    f"({param.get('description') or 'no description'}).")

        pairs = []
        if isinstance(filters, dict):
            pairs = [(k, "=", v) for k, v in filters.items()]
        elif filters:
            for item in filters:
                if isinstance(item, dict):
                    key = item.get("column") or item.get("filter_id")
                    pairs.append((key, str(item.get("op") or item.get("operator") or "="), item.get("value")))
                else:
                    pairs.append((item[0], "=", item[1]) if len(item) == 2 else tuple(item))
        checked = []
        for key, op, value in pairs:
            flt = self.filter_for(str(key))
            if flt is None:
                approved = ", ".join(str(f.get("column")) for f in self.approved_filters) or "none"
                raise ContractError(
                    f"{key!r} is not an approved filter on report {self.id}. Approved: {approved}. "
                    f"Filtering on anything else makes the answer an ad-hoc query, not this report.")
            ops = flt.get("operators") or "="
            ops = [ops] if isinstance(ops, str) else list(ops)
            if str(op).upper() not in [str(o).upper() for o in ops]:
                raise ContractError(f"Filter {flt.get('filter_id')} allows {', '.join(map(str, ops))}, "
                                    f"not {op!r}.")
            declared = flt.get("data_type") or (self.column(str(flt.get("column"))) or {}).get("type") or "STRING"
            if str(op).upper() == "IS NULL":
                checked.append((str(flt.get("column")), "IS NULL", None))
                continue
            if str(op).upper() == "LIKE":
                declared = "STRING"      # LIKE matches text, whatever the column's type
            values = value if isinstance(value, (list, tuple)) else [value]
            for one in values:
                if not _type_ok(one, declared):
                    raise ContractError(f"Filter {flt.get('filter_id')} expects {declared}; {one!r} is not.")
                allowed = flt.get("allowed")
                if isinstance(allowed, list) and allowed and str(one) not in set(map(str, allowed)):
                    raise ContractError(
                        f"{one!r} is not an approved value for {flt.get('filter_id')}. Allowed: "
                        f"{', '.join(map(str, allowed[:20]))}{' ...' if len(allowed) > 20 else ''}.")
            checked.append((str(flt.get("column")), str(op).upper(), value))

        declared_cols = self.column_names
        if columns:
            for name in dict.fromkeys(columns):
                if list(columns).count(name) > 1:
                    raise DuplicateColumn(f"duplicate column: {name}")
            unknown = [c for c in columns if c not in declared_cols]
            if unknown:
                raise ContractError(f"Report {self.id} does not return: {', '.join(unknown)}.")
            picked = tuple(columns)
        else:
            picked = tuple(declared_cols)

        if len(picked) < len(declared_cols):
            basis = f"ad hoc: variant of {self.id}"
        elif self.status == "certified":
            basis = "certified"
        else:
            basis = "governed"
        return Binding(report_id=self.id, object=self.object, basis=basis,
                       parameters=resolved, filters=tuple(checked), columns=picked)


@dataclass
class Registry:
    raw: dict
    path: str = ""

    @property
    def reports(self) -> list:
        return [Report(r) for r in (self.raw.get("reports") or [])]

    def get(self, key: str) -> Report:
        key_l = str(key).lower()
        for report in self.reports:
            if report.id.lower() == key_l or report.name.lower() == key_l or report.object.lower() == key_l:
                return report
        raise ContractError(f"No report {key!r} in the registry.")

    def validate(self) -> list:
        out = []
        if not self.raw.get("reports"):
            out.append(Problem("error", "registry", "no reports"))
        seen = {}
        for report in self.reports:
            if report.id in seen:
                out.append(Problem("error", "registry", f"report id {report.id} appears twice"))
            seen[report.id] = True
            out.extend(report.validate())
        names = [r.name.lower() for r in self.reports]
        for name in sorted({n for n in names if names.count(n) > 1}):
            out.append(Problem("warning", "registry", f"two reports are both named {name!r}; "
                                                      f"look them up by id"))
        return out


def load(path) -> Registry:
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as fh:
            return Registry(json.load(fh), str(path))
    except OSError as e:
        raise SystemExit(f"registry {path} could not be read ({e}).")
    except ValueError as e:
        raise SystemExit(f"registry {path} is not valid JSON ({e}).")


def cmd_validate(args) -> int:
    registry = load(args.registry)
    problems = registry.validate()
    for problem in problems:
        print(problem)
    errors = sum(1 for p in problems if p.severity == "error")
    warnings = len(problems) - errors
    total = len(registry.reports)
    print(f"\n{total} report(s): {errors} error(s), {warnings} warning(s)")
    return 1 if errors else 0


def cmd_describe(args) -> int:
    report = load(args.registry).get(args.report)
    mark = report.status + ("" if report.runnable else ", not runnable")
    print(f"{report.id}  {report.name}  [{mark}]")
    print(f"  object        {report.object or '-'}")
    print(f"  source views  {', '.join(report.raw.get('source_views') or []) or '-'}")
    if report.raw.get("blocked_reason"):
        print(f"  blocked       {report.raw['blocked_reason']}")
    if report.raw.get("missing_columns"):
        print(f"  missing       {', '.join(map(str, report.raw['missing_columns']))}")
    print("  columns")
    for col in report.columns:
        print(f"    {str(col.get('name')):<32} {str(col.get('type') or '?'):<12} {col.get('label') or ''}")
    print("  parameters")
    for param in report.parameters or []:
        allowed = param.get("allowed")
        shown = "any" if not allowed else ", ".join(map(str, allowed[:8])) + (" ..." if len(allowed) > 8 else "")
        flag = "required" if param.get("required") else "optional"
        print(f"    {str(param.get('name')):<32} {str(param.get('type') or 'STRING'):<12} {flag}; "
              f"column {param.get('column') or '-'}; allowed: {shown}")
    if not report.parameters:
        print("    (none)")
    print("  approved filters")
    for flt in report.approved_filters or []:
        allowed = flt.get("allowed")
        shown = "any" if not allowed else ", ".join(map(str, allowed[:8])) + (" ..." if len(allowed) > 8 else "")
        ops = flt.get("operators") or "="
        print(f"    {str(flt.get('filter_id')):<32} {str(flt.get('column')):<24} "
              f"{ops if isinstance(ops, str) else ' '.join(ops)}; allowed: {shown}")
    if not report.approved_filters:
        print("    (none)")
    return 0


def cmd_check(args) -> int:
    report = load(args.registry).get(args.report)
    try:
        params = json.loads(args.params) if args.params else {}
        filters = json.loads(args.filters) if args.filters else None
    except ValueError as e:
        raise SystemExit(f"--params / --filters must be JSON ({e}).")
    columns = [c.strip() for c in args.columns.split(",")] if args.columns else None
    try:
        binding = report.resolve(params=params, filters=filters, columns=columns)
    except DuplicateColumn as e:
        print(f"REFUSED  {e}", file=sys.stderr)
        return 2
    except ContractError as e:
        print(f"REFUSED  {e}")
        return 1
    print(f"OK       {binding.report_id} over {binding.object}")
    print(f"  basis      {binding.basis}")
    print(f"  parameters {binding.named or '(none)'}")
    print(f"  filters    {[f'{c} {o} {v}' for c, o, v in binding.filters] or '(none)'}")
    print(f"  columns    {', '.join(binding.columns)}")
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--registry", required=True, help="report definitions JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", parents=[common])
    p = sub.add_parser("describe", parents=[common])
    p.add_argument("report")
    p = sub.add_parser("check", parents=[common])
    p.add_argument("report")
    p.add_argument("--params")
    p.add_argument("--filters")
    p.add_argument("--columns")
    args = ap.parse_args(argv)
    return {"validate": cmd_validate, "describe": cmd_describe, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
