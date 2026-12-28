#!/usr/bin/env python3
"""tenant_isolation.py - scaffold the tenant model as warehouse DDL, then audit that it is really there.

Answers "can one tenant ever see, or write, another tenant's rows - and how would we know?". The
tenant model is decided once (see the decision matrix in README.md), written down as a small spec,
and turned into the same shape of enforcement on every engine:

    - a row policy on EVERY tenant table, keyed on the tenant column;
    - column masks for classified columns, with named unmask roles: written in the spec as
      column-actions actions, or derived from column-classify's classes for the release destination;
    - reader / writer roles per tenant, plus a break-glass role whose every use is logged;
    - the session-context pattern: the tenant is set ONCE from the authenticated identity
      (role membership), never from a query parameter or a request field.

`audit` is the other half: a generator only proves what it would have created. Audit reads what
the catalog says exists (columns.csv, optional policies.csv) and lists every tenant table that is
missing its tenant column or its policy.

Usage:
    python tenant_isolation.py generate --spec tenants.json [--vendor postgres|snowflake|databricks|
                                        redshift|sqlserver|all] [--out <file-or-dir>]
                                        [--classes column_classes.csv --policy policy.json]
    python tenant_isolation.py audit    --columns columns.csv [--policies policies.csv]
                                        [--spec tenants.json] [--tenant-key tenant_id] [--strict]
                                        [--out tenant_audit.csv]

Inputs:
    --spec       the tenant spec (copy tenant-isolation.example.json): app prefix, tenant key type,
                 session key, tenants, tables (name, tenant_key, columns, masks), unmask roles,
                 break-glass settings. Identifiers are validated; anything odd is exit 2. A mask is
                 {"column": c, "action": <action>}, the action in column-actions' vocabulary; the
                 engines render keep (no mask), null, redact, {"action": "mask", "keep_last": 4} and
                 {"action": "mask", "keep_domain": true}; drop renders as null. Anything else is exit 2.
    --classes    column-classify's column_classes.csv (with --policy, the client policy it was
                 written under). Each classified column of a spec table whose release action is not
                 keep gets that action as a mask; where the spec already masks it, the stricter
                 action wins, and two different actions of the same strictness are exit 2. A class without a release rule is a gap: reported, exit 1, nothing
                 written. A classification made under another policy is exit 2.
    --vendor     which generator(s) to run (default postgres). Generators live in <vendor>/generator.py
                 and only EMIT SQL - nothing is executed. Review it, then apply it with your own
                 migration tool (e.g. ../sql-migrate/).
    --columns    catalog columns CSV with `table` (or `object`) and `column` headers - the same shape
                 the catalog-harvest module and column-classify use.
    --policies   policies CSV with `table` and `policy` headers; optional `rls_enabled`,
                 `rls_forced` (true/false) columns are checked when present.
    --strict     every table must either carry the tenant column or be listed in the spec's
                 `exempt_tables` - an unlisted shared table is a finding.

Outputs:
    generate     SQL on stdout, or <out>/<vendor>.sql per vendor (--vendor all needs a directory);
                 with gaps, the gap lines on stdout and no SQL
    audit        tenant_audit.csv (table, finding, detail) and a summary on stdout

Exit codes: 0 clean, 1 audit findings or class gaps, 2 bad input or config (fail closed).
Standard library only. Needs the column-actions, data-classes and column-classify modules, found by
name through `_kitpath`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

try:
    sys.path.insert(0, str(resolve("column-actions", start=HERE)))
    sys.path.insert(0, str(resolve("data-classes", start=HERE)))
    from column_actions import actions  # noqa: E402
    from column_actions.actions import ActionError  # noqa: E402
    from column_actions.resolve import explain  # noqa: E402
    from data_classes.policy import PolicyError, load_policy, parse_policy  # noqa: E402,F401

    _spec = importlib.util.spec_from_file_location("column_classify",
                                                   str(resolve("column-classify", "column_classify", start=HERE)))
    column_classify = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(column_classify)
except LookupError as exc:  # a required module is not in the registry: bad input, exit 2
    if __name__ != "__main__":
        raise
    print(f"tenant-isolation: required module missing: {exc}", file=sys.stderr)
    sys.exit(2)

VENDORS = ("postgres", "snowflake", "databricks", "redshift", "sqlserver")
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}(\.[A-Za-z_][A-Za-z0-9_]{0,62}){0,2}$")
TENANT_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SESSION_KEY = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$")
KEY_TYPES = ("text", "uuid", "integer", "bigint")
# A mask is read by a tenant's own users through the warehouse, so classes resolve for release.
DESTINATION = "release"
TENANT_ISOLATION_SUPPORTS = frozenset({"keep", "null", "redact", "mask"})
# What every vendor generator renders, keyed by mask_key: (action, keep_last, keep_domain).
RENDERED = (("redact", None, None), ("null", None, None), ("mask", 4, None), ("mask", None, True))
# The old `mask` kinds; a spec still using one fails with the action that replaces it.
OLD_MASKS = {"last4": '{"action": "mask", "keep_last": 4}', "email": '{"action": "mask", "keep_domain": true}',
             "redact": '{"action": "redact"}', "null": '{"action": "null"}'}


class SpecError(Exception):
    """The spec is unusable. Reported, then exit 2."""


def _ident(value, what, pattern=IDENT) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise SpecError(f"{what} {value!r} is not a plain identifier ({pattern.pattern})")
    return value


def mask_key(action: dict) -> tuple:
    """The generators' key for an action: (name, keep_last, keep_domain), unset params as None."""
    return (action["action"], action.get("keep_last") or None, action.get("keep_domain") or None)


def mask_action(spec, where: str) -> dict:
    """Normalise one mask's action and refuse one the engines cannot render. `keep` means no mask.
    `drop` renders as null: a column cannot be dropped from a tenant table, and NULL is the closest."""
    action = actions.normalise(spec, where=where)
    if action["action"] == "drop":
        action = {"action": "null"}
    actions.require_supported(action, TENANT_ISOLATION_SUPPORTS, tool="tenant-isolation", where=where)
    if action["action"] == "keep":
        return action
    if action.get("scope") == "value":
        action.pop("scope")
    if "text" in action:
        raise SpecError(f"{where}: redact renders as '****' on every engine; drop its text param")
    if mask_key(action) not in RENDERED:
        raise SpecError(f"{where}: the engines cannot render {json.dumps(action, sort_keys=True)}; a mask is "
                        f'{{"action": "mask", "keep_last": 4}} or {{"action": "mask", "keep_domain": true}}')
    return action


def load_spec(path) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SpecError(f"cannot read spec {path}: {e}")
    spec = normalize(raw)
    spec["_sha256"] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return spec


def normalize(raw: dict) -> dict:
    """Validate a raw spec and return the shape every generator relies on."""
    if not isinstance(raw, dict):
        raise SpecError("spec must be a JSON object")
    app = _ident(raw.get("app", "app"), "app prefix")
    key_type = raw.get("tenant_key_type", "text")
    if key_type not in KEY_TYPES:
        raise SpecError(f"tenant_key_type must be one of {KEY_TYPES}, not {key_type!r}")
    session_key = raw.get("session_key", "app.tenant_id")
    if not isinstance(session_key, str) or not SESSION_KEY.match(session_key):
        raise SpecError(f"session_key {session_key!r} must look like 'app.tenant_id'")
    sec = _ident(raw.get("security_schema", f"{app}_security"), "security_schema")

    tenants = []
    for t in raw.get("tenants") or []:
        tid = t.get("id") if isinstance(t, dict) else t
        tenants.append(_ident(tid, "tenant id", TENANT_ID))
    if not tenants:
        raise SpecError("spec lists no tenants")
    if len(set(tenants)) != len(tenants):
        raise SpecError("duplicate tenant id")

    unmask_default = [_ident(r, "unmask role") for r in raw.get("unmask_roles") or []]
    tables = []
    for t in raw.get("tables") or []:
        if not isinstance(t, dict):
            raise SpecError("each table must be an object")
        name = _ident(t.get("name"), "table name", QUALIFIED)
        key = _ident(t.get("tenant_key", raw.get("tenant_key", "tenant_id")), f"{name} tenant_key")
        cols = [_ident(c, f"{name} column") for c in t.get("columns") or []]
        if cols and key not in cols:
            raise SpecError(f"{name}: tenant_key {key} is not in its columns list")
        masks = []
        for m in t.get("masks") or []:
            if not isinstance(m, dict):
                raise SpecError(f"{name}: each mask must be an object")
            col = _ident(m.get("column"), f"{name} mask column")
            if "mask" in m:
                raise SpecError(f"{name}.{col}: `mask` is no longer read; write the action instead: "
                                f'"action": {OLD_MASKS.get(m["mask"], "<a column-actions action>")}')
            if "action" not in m:
                raise SpecError(f"{name}.{col}: a mask needs an `action`, e.g. \"action\": \"redact\"")
            try:
                action = mask_action(m["action"], f"{name}.{col}")
            except ActionError as e:
                raise SpecError(str(e))
            _check_mask_column(name, key, cols, col)
            unmask = [_ident(r, "unmask role") for r in m.get("unmask_roles", unmask_default)]
            if action["action"] != "keep":
                masks.append({"column": col, "action": action, "unmask_roles": unmask})
        tables.append({"name": name, "schema": name.rsplit(".", 1)[0] if "." in name else "",
                       "table": name.rsplit(".", 1)[-1], "tenant_key": key, "columns": cols,
                       "masks": masks})
    if not tables:
        raise SpecError("spec lists no tenant tables")
    if len({t["name"].lower() for t in tables}) != len(tables):
        raise SpecError("duplicate table name")

    bg = raw.get("break_glass") or {}
    break_glass = {
        "role": _ident(bg.get("role", f"{app}_break_glass"), "break_glass.role"),
        "audit_table": _ident(bg.get("audit_table", f"{sec}.break_glass_log"), "break_glass.audit_table",
                              QUALIFIED),
        "max_minutes": int(bg.get("max_minutes", 60)),
        "min_reason_chars": int(bg.get("min_reason_chars", 15)),
    }
    if not 1 <= break_glass["max_minutes"] <= 1440:
        raise SpecError("break_glass.max_minutes must be between 1 and 1440")

    exempt = [_ident(x, "exempt table", QUALIFIED) for x in raw.get("exempt_tables") or []]
    spec = {"app": app, "tenant_key_type": key_type, "session_key": session_key,
            "security_schema": sec, "tenants": tenants, "tables": tables,
            "unmask_roles": sorted({r for t in tables for m in t["masks"] for r in m["unmask_roles"]}
                                   | set(unmask_default)),
            "unmask_default": unmask_default,
            "break_glass": break_glass, "exempt_tables": exempt, "_sha256": ""}
    return spec


def _check_mask_column(name, key, cols, col) -> None:
    if col == key:
        raise SpecError(f"{name}: the tenant key {col} cannot be masked; policies read it")
    if not cols:
        raise SpecError(f"{name}: masks need the table's full `columns` list (to build the view)")
    if col not in cols:
        raise SpecError(f"{name}: masked column {col} is not in its columns list")


def derive_masks(spec: dict, classes, policy) -> list:
    """Add a mask for each classified column of a spec table whose release action is not keep.

    Objects match tables as audit does (`c.s.t` matches `s.t`). Two objects that match the same
    table.column must resolve to the same action, or SpecError names them: row order never picks.
    Where the spec already masks the column the stricter action wins and its unmask roles stay;
    two different actions of the same rank raise SpecError (either one would leak what the other hides).
    A listed column no row names gets the policy's `unclassified` release rule; with such a rule, a
    table without its `columns` list raises SpecError (its view would expose every column).
    Returns the gap lines (classes without a release rule); with gaps, nothing is changed.
    """
    gaps, found = [], {}
    for row in classes.rows:
        hits = [t for t in spec["tables"] if _same_table(row.object, t["name"])]
        if not hits:
            continue                                   # not a tenant table: not this tool's business
        res = column_classify.resolve_for(row, policy, DESTINATION)
        if res.gaps:
            gaps.append(explain(res, column=f"{row.object}.{row.column}"))
        for t in hits:
            found.setdefault((t["name"], row.column), []).append((row, res))
    if gaps:
        return gaps
    rest = column_classify.resolve_unclassified(policy, DESTINATION)
    if rest.action["action"] != "keep":                # columns no row names get the policy's rule
        for t in spec["tables"]:
            if not t["columns"]:
                raise SpecError(f"{t['name']}: the policy's unclassified {DESTINATION} rule is "
                                f"{json.dumps(rest.action, sort_keys=True)}; list the table's full `columns` "
                                f"so the columns nothing classified can be masked")
            for col in t["columns"]:
                found.setdefault((t["name"], col), [(None, rest)])
    for t in spec["tables"]:
        by_col = {m["column"]: m for m in t["masks"]}
        tname = t["name"]
        listed = [c for c in t["columns"] if (tname, c) in found]
        for col in listed + sorted(c for n, c in found if n == tname and c not in t["columns"]):
            hits = found[(tname, col)]
            res = hits[0][1]
            if any(r.action != res.action for _, r in hits[1:]):
                objects = ", ".join(f"{row.object} ({json.dumps(r.action, sort_keys=True)} from {r.source})"
                                    for row, r in hits)
                raise SpecError(f"column {tname}.{col} resolves differently under {objects}; make the "
                                f"classes or overrides agree, or classify one object only")
            if res.action["action"] == "keep":
                continue
            if col == t["tenant_key"] and res.source == "unclassified":
                raise SpecError(f"{tname}: the tenant key {col} cannot be masked; policies read it. It has no "
                                f"class, so the policy's unclassified {DESTINATION} rule "
                                f"{json.dumps(res.action, sort_keys=True)} applies: give it a class whose "
                                f"{DESTINATION} rule keeps it, or a keep override in column-classify")
            where = f"{tname}.{col} ({res.source}, destination {DESTINATION})"
            action = mask_action(res.action, where)
            _check_mask_column(tname, t["tenant_key"], t["columns"], col)
            if col in by_col:
                mine = by_col[col]["action"]
                if actions.rank(mine) == actions.rank(action) and mask_key(mine) != mask_key(action):
                    raise SpecError(f"{tname}.{col}: the spec masks it as {json.dumps(mine, sort_keys=True)} and "
                                    f"the classes as {json.dumps(action, sort_keys=True)} ({res.source}); neither is "
                                    f"stricter, so write one action for it in the spec")
                by_col[col]["action"] = actions.stricter(mine, action)
            else:
                by_col[col] = {"column": col, "action": action, "unmask_roles": list(spec["unmask_default"])}
                t["masks"].append(by_col[col])
    return []


def reader_role(spec, tenant) -> str:
    return f"{spec['app']}_{tenant}_reader"


def writer_role(spec, tenant) -> str:
    return f"{spec['app']}_{tenant}_writer"


def tenant_roles(spec):
    """(tenant, role, kind) for every per-tenant role, in a stable order."""
    for t in spec["tenants"]:
        yield t, reader_role(spec, t), "reader"
        yield t, writer_role(spec, t), "writer"


def view_name(table: dict, suffix: str = "v") -> str:
    return f"{table['name']}_{suffix}"


def header(spec, vendor: str) -> str:
    return (f"-- Generated by tenant_isolation.py for {vendor}. Review before applying; nothing here was "
            f"executed.\n-- spec sha256: {spec.get('_sha256') or 'n/a'}\n"
            f"-- tenants: {', '.join(spec['tenants'])}\n"
            f"-- tables : {', '.join(t['name'] for t in spec['tables'])}\n\n")


def load_generator(vendor: str):
    if vendor not in VENDORS:
        raise SpecError(f"unknown vendor {vendor!r}; choose from {', '.join(VENDORS)}")
    path = HERE / vendor / "generator.py"
    mod_spec = importlib.util.spec_from_file_location(f"tenant_isolation_{vendor}_generator", path)
    if mod_spec is None or not path.exists():
        raise SpecError(f"generator for {vendor} is missing ({path})")
    module = importlib.util.module_from_spec(mod_spec)
    sys.modules.setdefault("tenant_isolation", sys.modules.get(__name__))
    mod_spec.loader.exec_module(module)
    return module


def generate(spec: dict, vendor: str) -> str:
    return load_generator(vendor).generate(spec)


# ---------------------------------------------------------------- audit

def _read_csv(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))
    except OSError as e:
        raise SpecError(f"cannot read {path}: {e}")


def _norm(name: str) -> str:
    return (name or "").strip().strip('"').lower()


def _same_table(a: str, b: str) -> bool:
    """`c.s.t` matches `s.t` and `t`: catalogs qualify names to different depths."""
    a, b = _norm(a), _norm(b)
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("t", "true", "yes", "y", "1", "on")


def audit(columns_rows, policies_rows=None, spec=None, tenant_key="tenant_id", strict=False):
    """Return a list of (table, finding, detail) rows, sorted."""
    if columns_rows and not any(k in columns_rows[0] for k in ("table", "object")):
        raise SpecError("columns CSV needs a `table` (or `object`) header")
    if columns_rows and "column" not in columns_rows[0]:
        raise SpecError("columns CSV needs a `column` header")
    cols = {}
    for r in columns_rows:
        t = r.get("table") or r.get("object") or ""
        if t:
            cols.setdefault(_norm(t), set()).add(_norm(r.get("column", "")))

    expected = {}                       # catalog table -> tenant key it must carry
    findings = []
    spec_tables = spec["tables"] if spec else []
    for st in spec_tables:
        hits = [t for t in cols if _same_table(t, st["name"])]
        if not hits:
            findings.append((st["name"], "table_not_found", "listed in the spec, absent from columns.csv"))
        for t in hits:
            expected[t] = st["tenant_key"].lower()
    default_key = tenant_key.lower()
    for t, names in cols.items():
        if t not in expected and default_key in names:
            expected[t] = default_key           # carries a tenant column, so it is tenant-scoped

    for t, key in sorted(expected.items()):
        if key not in cols[t]:
            findings.append((t, "missing_tenant_column", f"tenant table has no `{key}` column"))

    exempt = spec["exempt_tables"] if spec else []
    if strict:
        for t in sorted(cols):
            if t not in expected and not any(_same_table(t, e) for e in exempt):
                findings.append((t, "unscoped_table",
                                 f"no `{default_key}` column and not in exempt_tables"))

    if policies_rows is not None:
        if policies_rows and "table" not in policies_rows[0]:
            raise SpecError("policies CSV needs a `table` header")
        for t in sorted(expected):
            rows = [p for p in policies_rows if _same_table(p.get("table", ""), t)]
            named = [p for p in rows if (p.get("policy") or "").strip()]
            if not named:
                findings.append((t, "missing_policy", "tenant table has no row policy"))
            if rows and "rls_enabled" in rows[0] and not any(_truthy(p.get("rls_enabled")) for p in rows):
                findings.append((t, "rls_not_enabled", "a policy exists but row security is off"))
            if rows and "rls_forced" in rows[0] and not any(_truthy(p.get("rls_forced")) for p in rows):
                findings.append((t, "rls_not_forced",
                                 "table owner bypasses the policy (postgres: FORCE ROW LEVEL SECURITY)"))
    return sorted(set(findings))


# ---------------------------------------------------------------- CLI

def cmd_generate(args) -> int:
    spec = load_spec(args.spec)
    if args.classes:
        if not args.policy:
            raise SpecError("--classes needs --policy, the client policy column-classify ran under")
        policy = load_policy(args.policy)
        classes = column_classify.load_classes(args.classes)
        column_classify.require_policy(classes, policy)
        gaps = derive_masks(spec, classes, policy)
        if gaps:
            print(f"FAIL  classes with no {DESTINATION} rule (add the rule to the policy, or an override in "
                  f"column-classify); nothing written:")
            for g in gaps:
                print(f"      - {g}")
            return 1
    vendors = VENDORS if args.vendor == "all" else (args.vendor,)
    outputs = {v: generate(spec, v) for v in vendors}
    if not args.out:
        for v in vendors:
            sys.stdout.write(outputs[v] + "\n")
        return 0
    out = Path(args.out)
    if len(vendors) > 1 or out.is_dir() or not out.suffix:
        out.mkdir(parents=True, exist_ok=True)
        for v in vendors:
            (out / f"{v}.sql").write_text(outputs[v], encoding="utf-8")
            print(f"wrote {out / (v + '.sql')}")
    else:
        out.write_text(outputs[vendors[0]], encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_audit(args) -> int:
    spec = load_spec(args.spec) if args.spec else None
    columns_rows = _read_csv(args.columns)
    policies_rows = _read_csv(args.policies) if args.policies else None
    findings = audit(columns_rows, policies_rows, spec, args.tenant_key, args.strict)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["table", "finding", "detail"])
        w.writerows(findings)
    if policies_rows is None:
        print("NOTE  --policies not given: policy presence was NOT checked")
    for t, f, d in findings:
        print(f"FAIL  {f:22} {t}  ({d})")
    print(f"{len(findings)} finding(s); wrote {args.out}")
    return 1 if findings else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Scaffold and audit the tenant isolation model.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="emit policies, masks and roles as SQL")
    g.add_argument("--spec", required=True)
    g.add_argument("--vendor", default="postgres", choices=VENDORS + ("all",))
    g.add_argument("--out")
    g.add_argument("--classes", help="column_classes.csv written by column-classify under --policy")
    g.add_argument("--policy", help="the client policy (data-classes); required with --classes")
    a = sub.add_parser("audit", help="find tenant tables missing the tenant column or a policy")
    a.add_argument("--columns", required=True)
    a.add_argument("--policies")
    a.add_argument("--spec")
    a.add_argument("--tenant-key", default="tenant_id")
    a.add_argument("--strict", action="store_true")
    a.add_argument("--out", default="tenant_audit.csv")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return cmd_generate(args) if args.cmd == "generate" else cmd_audit(args)
    except (SpecError, ActionError, PolicyError, column_classify.ClassifyError) as e:
        sys.stderr.write(f"tenant_isolation: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
