#!/usr/bin/env python3
"""contract_check.py - API contract testing with the standard library: validate responses against
an OpenAPI spec, diff two specs for breaking changes, snapshot response shapes, serve a mock from
the spec's examples, and verify consumer expectations.

Answers "will this API change break anyone, and does the running service still return what the
spec says?" without Pact, Schemathesis, Prism or a broker. You can't install those in some
environments, and they would cost a day you don't have in others.

Usage:
    python contract_check.py validate --spec api.json --config cases.json [--live --base-url URL]
    python contract_check.py validate --spec api.json --path /items/{id} --method get --status 200 resp.json ...
    python contract_check.py diff old.json new.json [--json]
    python contract_check.py snapshot (--config cases.json [--live --base-url URL] | FILE ...) --out shapes.json
    python contract_check.py verify   (--config cases.json [--live --base-url URL] | FILE ...) --snapshot shapes.json
    python contract_check.py mock --spec api.json [--port 8080] [--latency-ms 0] [--error-rate 0.0] [--seed N]
    python contract_check.py verify-consumer --spec api.json --expectations consumer.json [--live --base-url URL]

Inputs:
    --spec          OpenAPI 3.0 document, JSON (no YAML parser in the standard library; convert once)
    --config        cases file (copy contract-check.example.json): each case names a recorded
                    response `file` and/or a concrete `request_path`, plus the spec `path`,
                    `method` and expected `status`
    --live          fetch each case from --base-url instead of reading its file (GET unless the
                    case has `method` + `body`)
    --expectations  consumer expectations (see consumer/README.md)

Schema subset (validate, mock request checks): type (incl. OpenAPI nullable), required, properties,
additionalProperties (bool or schema), enum, const, minimum/maximum (+exclusive), minLength/
maxLength, pattern, items, minItems/maxItems, oneOf/anyOf/allOf, local $ref, format: date,
date-time, email, uuid.

Exit codes: 0 clean, 1 a contract violation / breaking change / shape drift, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
FORMATS = {
    "date-time": re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$"),
    "email": re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    "uuid": re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
}


class InputError(Exception):
    """Bad input: exit 2."""


# ------------------------------------------------------------------------------ schema subset
def resolve_ref(root: Dict[str, Any], ref: str) -> Any:
    if not ref.startswith("#"):
        raise InputError(f"only local $ref is supported: {ref}")
    node: Any = root
    for part in ref[1:].lstrip("/").split("/") if ref != "#" else []:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise InputError(f"unresolvable $ref: {ref}")
    return node


def deref(schema: Any, root: Dict[str, Any], depth: int = 0) -> Any:
    while isinstance(schema, dict) and "$ref" in schema:
        if depth > 50:
            raise InputError("$ref chain too deep (cycle?)")
        schema, depth = resolve_ref(root, schema["$ref"]), depth + 1
    return schema


def type_ok(value: Any, t: str) -> bool:
    if isinstance(value, bool):
        return t == "boolean"
    if t == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if t == "number":
        return isinstance(value, (int, float))
    if t == "null":
        return value is None
    py = {"string": str, "boolean": bool, "object": dict, "array": list}.get(t)
    return py is not None and isinstance(value, py)


def jtype(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return {str: "string", dict: "object", list: "array"}[type(value)]


def is_date(s: str) -> bool:
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return False
    try:
        dt.date(int(s[:4]), int(s[5:7]), int(s[8:]))
        return True
    except ValueError:
        return False


def validate(value: Any, schema: Any, root: Dict[str, Any], path: str = "$", depth: int = 0) -> List[str]:
    """Return a list of 'path: problem' strings. Empty means valid."""
    if depth > 64:
        return [f"{path}: schema nesting too deep"]
    schema = deref(schema, root)
    if schema is True or schema == {} or schema is None:
        return []
    if schema is False:
        return [f"{path}: no value allowed here"]
    errs: List[str] = []
    if value is None and schema.get("nullable") is True:
        return []
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(type_ok(value, x) for x in types):
            return [f"{path}: expected {'|'.join(types)}, got {jtype(value)}"]
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: must equal {json.dumps(schema['const'])}")
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {json.dumps(value)} not in enum {json.dumps(schema['enum'])}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} > maximum {schema['maximum']}")
        for k, cmp in (("exclusiveMinimum", lambda a, b: a <= b), ("exclusiveMaximum", lambda a, b: a >= b)):
            bound = schema.get(k)
            if isinstance(bound, (int, float)) and not isinstance(bound, bool) and cmp(value, bound):
                errs.append(f"{path}: {value} violates {k} {bound}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: length {len(value)} < minLength {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: length {len(value)} > maxLength {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: does not match pattern {schema['pattern']}")
        fmt = schema.get("format")
        if fmt == "date" and not is_date(value):
            errs.append(f"{path}: not a date (YYYY-MM-DD)")
        elif fmt in FORMATS and not FORMATS[fmt].match(value):
            errs.append(f"{path}: not a valid {fmt}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: {len(value)} items < minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: {len(value)} items > maxItems {schema['maxItems']}")
        if "items" in schema:
            for i, v in enumerate(value):
                errs += validate(v, schema["items"], root, f"{path}[{i}]", depth + 1)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for r in schema.get("required", []):
            if r not in value:
                errs.append(f"{path}: missing required field '{r}'")
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], root, f"{path}.{k}", depth + 1)
            else:
                ap = schema.get("additionalProperties", True)
                if ap is False:
                    errs.append(f"{path}: unexpected field '{k}'")
                elif isinstance(ap, dict):
                    errs += validate(v, ap, root, f"{path}.{k}", depth + 1)
    if "allOf" in schema:
        for s in schema["allOf"]:
            errs += validate(value, s, root, path, depth + 1)
    if "anyOf" in schema and not any(not validate(value, s, root, path, depth + 1) for s in schema["anyOf"]):
        errs.append(f"{path}: matches none of anyOf")
    if "oneOf" in schema:
        n = sum(1 for s in schema["oneOf"] if not validate(value, s, root, path, depth + 1))
        if n != 1:
            errs.append(f"{path}: matches {n} of oneOf (exactly 1 required)")
    return errs


# ----------------------------------------------------------------------------------- spec io
def load_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError as exc:
        raise InputError(f"{path}: {exc}")
    except ValueError as exc:
        raise InputError(f"{path}: not valid JSON ({exc}). YAML specs must be converted to JSON first")


def load_spec(path: str) -> Dict[str, Any]:
    spec = load_json(path)
    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        raise InputError(f"{path}: not an OpenAPI document (no 'paths' object)")
    return spec


def operations(spec: Dict[str, Any]):
    for p, item in sorted(spec["paths"].items()):
        item = deref(item, spec)
        for m in METHODS:
            if isinstance(item, dict) and m in item:
                yield p, m, item, deref(item[m], spec)


def json_content(node: Any, spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    node = deref(node, spec) or {}
    content = node.get("content", {}) if isinstance(node, dict) else {}
    for ctype in ("application/json", *sorted(content)):
        if ctype in content and ("json" in ctype or ctype == "*/*"):
            return content[ctype]
    return None


def response_schema(spec: Dict[str, Any], path: str, method: str, status: int) -> Any:
    op = deref(spec["paths"].get(path, {}), spec).get(method.lower())
    if op is None:
        raise InputError(f"spec has no operation {method.upper()} {path}")
    responses = deref(op, spec).get("responses", {})
    resp = responses.get(str(status)) or responses.get(f"{str(status)[0]}XX") or responses.get("default")
    if resp is None:
        raise InputError(f"spec has no response {status} for {method.upper()} {path}")
    media = json_content(resp, spec)
    return (media or {}).get("schema", {})


def template_regex(template: str) -> "re.Pattern[str]":
    parts = re.split(r"(\{[^}/]+\})", template)
    return re.compile("^" + "".join("([^/]+)" if p.startswith("{") else re.escape(p) for p in parts) + "/?$")


def match_path(spec: Dict[str, Any], concrete: str) -> Optional[str]:
    """Most specific template matching a concrete path (fewest parameters wins)."""
    hits = [t for t in spec["paths"] if template_regex(t).match(concrete)]
    return min(hits, key=lambda t: (t.count("{"), -len(t))) if hits else None


# ---------------------------------------------------------------------------------- fetching
def fetch(base: str, path: str, method: str = "GET", body: Any = None, timeout: float = 10.0) -> Tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method.upper(),
                                 headers={"Accept": "application/json", **({"Content-Type": "application/json"} if data else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        with exc:
            status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        return status, raw.decode("utf-8", "replace")


def load_cases(path: str) -> Tuple[List[Dict[str, Any]], Path]:
    cfg = load_json(path)
    cases = cfg.get("cases") if isinstance(cfg, dict) else None
    if not isinstance(cases, list) or not cases:
        raise InputError(f"{path}: needs a non-empty 'cases' list")
    names = set()
    for i, c in enumerate(cases):
        if not isinstance(c, dict) or not c.get("name"):
            raise InputError(f"{path}: case {i} needs a 'name'")
        if c["name"] in names:
            raise InputError(f"{path}: duplicate case name {c['name']}")
        names.add(c["name"])
    return cases, Path(path).resolve().parent


def case_body(case: Dict[str, Any], base_dir: Path, live: Optional[str]) -> Tuple[Optional[int], Any]:
    if live:
        rp = case.get("request_path")
        if not rp:
            raise InputError(f"case {case['name']}: --live needs 'request_path'")
        return fetch(live, rp, case.get("method", "get") if "body" in case else "GET", case.get("body"))
    if not case.get("file"):
        raise InputError(f"case {case['name']}: needs 'file' (or run with --live)")
    return None, load_json(str((base_dir / case["file"])))


# ------------------------------------------------------------------------------------ validate
def cmd_validate(args) -> int:
    spec = load_spec(args.spec)
    failures = 0
    jobs: List[Tuple[str, str, str, int, Optional[int], Any]] = []
    if args.config:
        cases, base = load_cases(args.config)
        for c in cases:
            path = c.get("path") or (match_path(spec, c.get("request_path", "")) if c.get("request_path") else None)
            if not path:
                raise InputError(f"case {c['name']}: needs 'path' (spec template) or a matching 'request_path'")
            got_status, body = case_body(c, base, args.base_url if args.live else None)
            jobs.append((c["name"], path, c.get("method", "get"), int(c.get("status", 200)), got_status, body))
    else:
        if not (args.path and args.files):
            raise InputError("validate needs --config, or --path/--method/--status with response files")
        for f in args.files:
            jobs.append((f, args.path, args.method, args.status, None, load_json(f)))
    for name, path, method, status, got_status, body in jobs:
        problems = []
        if got_status is not None and got_status != status:
            problems.append(f"$: HTTP {got_status}, expected {status}")
        problems += validate(body, response_schema(spec, path, method, status), spec)
        failures += bool(problems)
        print(f"{'FAIL' if problems else 'PASS'}  {name}  ({method.upper()} {path} {status})")
        for p in problems:
            print(f"        {p}")
    print(f"{len(jobs) - failures}/{len(jobs)} responses match the contract")
    return 1 if failures else 0


# ---------------------------------------------------------------------------------------- diff
def type_set(schema: Dict[str, Any]) -> Optional[set]:
    t = schema.get("type")
    if t is None:
        return None
    s = set(t if isinstance(t, list) else [t])
    if schema.get("nullable"):
        s.add("null")
    return s


def covers(wide: set, narrow: set) -> bool:
    """True if every type in narrow is accepted by wide (number accepts integer)."""
    return all(t in wide or (t == "integer" and "number" in wide) for t in narrow)


def diff_schema(old: Any, new: Any, old_root, new_root, where: str, direction: str, out: Dict[str, List[str]], seen=None):
    """direction: 'request' (new must accept everything old accepted) or 'response' (new must not
    return anything old could not)."""
    seen = seen if seen is not None else set()
    key = (id(old), id(new))
    if key in seen:
        return
    seen.add(key)
    old, new = deref(old, old_root) or {}, deref(new, new_root) or {}
    if not isinstance(old, dict) or not isinstance(new, dict):
        return
    ot, nt = type_set(old), type_set(new)
    if ot and nt and ot != nt:
        if direction == "request" and not covers(nt, ot):
            out["breaking"].append(f"{where}: request type narrowed {sorted(ot)} -> {sorted(nt)}")
        elif direction == "response" and not covers(ot, nt):
            out["breaking"].append(f"{where}: response type changed {sorted(ot)} -> {sorted(nt)}")
        else:
            out["non_breaking"].append(f"{where}: type {sorted(ot)} -> {sorted(nt)}")
    if "enum" in old or "enum" in new:
        oe, ne = old.get("enum"), new.get("enum")
        if direction == "request":
            if ne is not None and (oe is None or any(v not in ne for v in oe)):
                gone = [v for v in (oe or []) if v not in ne] if oe else "unrestricted -> enum"
                out["breaking"].append(f"{where}: request enum narrowed (removed {json.dumps(gone)})")
            elif oe and ne and len(ne) > len(oe):
                out["non_breaking"].append(f"{where}: request enum widened")
        else:
            if oe is not None and (ne is None or any(v not in oe for v in ne)):
                added = [v for v in (ne or []) if v not in oe] if ne is not None else "enum -> unrestricted"
                out["breaking"].append(f"{where}: response enum widened (new {json.dumps(added)}); consumers may not handle it")
            elif oe and ne and len(ne) < len(oe):
                out["non_breaking"].append(f"{where}: response enum narrowed")
    op, np_ = old.get("properties", {}), new.get("properties", {})
    oreq, nreq = set(old.get("required", [])), set(new.get("required", []))
    if direction == "response":
        for k in sorted(op):
            if k not in np_:
                out["breaking"].append(f"{where}.{k}: response field removed")
            elif k in oreq and k not in nreq:
                out["breaking"].append(f"{where}.{k}: response field no longer required (may be absent)")
        for k in sorted(set(np_) - set(op)):
            out["non_breaking"].append(f"{where}.{k}: response field added")
    else:
        for k in sorted(nreq - oreq):
            out["breaking"].append(f"{where}.{k}: new required request field")
        for k in sorted(set(np_) - set(op) - nreq):
            out["non_breaking"].append(f"{where}.{k}: optional request field added")
        for k in sorted(set(op) - set(np_)):
            if new.get("additionalProperties") is False:
                out["breaking"].append(f"{where}.{k}: request field removed and additionalProperties is false")
            else:
                out["non_breaking"].append(f"{where}.{k}: request field removed (ignored if sent)")
        for k in ("maxLength", "maximum", "maxItems"):
            if k in new and (k not in old or new[k] < old[k]):
                out["breaking"].append(f"{where}: request {k} tightened to {new[k]}")
        for k in ("minLength", "minimum", "minItems"):
            if k in new and (k not in old or new[k] > old[k]):
                out["breaking"].append(f"{where}: request {k} tightened to {new[k]}")
    for k in sorted(set(op) & set(np_)):
        diff_schema(op[k], np_[k], old_root, new_root, f"{where}.{k}", direction, out, seen)
    if "items" in old and "items" in new:
        diff_schema(old["items"], new["items"], old_root, new_root, f"{where}[]", direction, out, seen)


def params_of(op: Dict[str, Any], item: Dict[str, Any], root) -> Dict[str, Dict[str, Any]]:
    out = {}
    for p in list(item.get("parameters", [])) + list(op.get("parameters", [])):
        p = deref(p, root)
        out[p["name"]] = p
    return out


def diff_specs(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {"breaking": [], "non_breaking": []}
    old_ops = {(p, m): (item, op) for p, m, item, op in operations(old)}
    new_ops = {(p, m): (item, op) for p, m, item, op in operations(new)}
    for p in sorted(set(old["paths"]) - set(new["paths"])):
        out["breaking"].append(f"{p}: path removed")
    for p in sorted(set(new["paths"]) - set(old["paths"])):
        out["non_breaking"].append(f"{p}: path added")
    for (p, m) in sorted(old_ops):
        if (p, m) not in new_ops:
            if p in new["paths"]:
                out["breaking"].append(f"{m.upper()} {p}: method removed")
            continue
        (oitem, oop), (nitem, nop) = old_ops[(p, m)], new_ops[(p, m)]
        where = f"{m.upper()} {p}"
        opar, npar = params_of(oop, oitem, old), params_of(nop, nitem, new)
        for name, prm in sorted(npar.items()):
            if name in opar:
                if opar[name].get("in") != prm.get("in"):
                    out["breaking"].append(f"{where}: parameter '{name}' moved {opar[name].get('in')} -> {prm.get('in')}")
                elif prm.get("required") and not opar[name].get("required"):
                    out["breaking"].append(f"{where}: parameter '{name}' is now required")
                diff_schema(opar[name].get("schema", {}), prm.get("schema", {}), old, new, f"{where} param {name}", "request", out)
            elif prm.get("required"):
                out["breaking"].append(f"{where}: new required parameter '{name}' ({prm.get('in')})")
            else:
                out["non_breaking"].append(f"{where}: optional parameter '{name}' added")
        for name in sorted(set(opar) - set(npar)):
            out["non_breaking"].append(f"{where}: parameter '{name}' removed (ignored if sent)")
        ob, nb = deref(oop.get("requestBody"), old), deref(nop.get("requestBody"), new)
        if nb and nb.get("required") and not (ob and ob.get("required")):
            out["breaking"].append(f"{where}: request body is now required")
        om, nm = json_content(ob, old) if ob else None, json_content(nb, new) if nb else None
        if om and nm:
            diff_schema(om.get("schema", {}), nm.get("schema", {}), old, new, f"{where} body", "request", out)
        ores, nres = oop.get("responses", {}), nop.get("responses", {})
        for code in sorted(ores):
            if code not in nres:
                kind = "breaking" if str(code).startswith("2") else "non_breaking"
                out[kind].append(f"{where}: response {code} removed")
                continue
            orm, nrm = json_content(ores[code], old), json_content(nres[code], new)
            if orm and nrm:
                diff_schema(orm.get("schema", {}), nrm.get("schema", {}), old, new, f"{where} {code}", "response", out)
            elif orm and not nrm:
                out["breaking"].append(f"{where} {code}: JSON body removed")
        for code in sorted(set(nres) - set(ores)):
            out["non_breaking"].append(f"{where}: response {code} added")
    for (p, m) in sorted(set(new_ops) - set(old_ops)):
        if p in old["paths"]:
            out["non_breaking"].append(f"{m.upper()} {p}: method added")
    return out


def cmd_diff(args) -> int:
    result = diff_specs(load_spec(args.old), load_spec(args.new))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"BREAKING ({len(result['breaking'])})")
        for b in result["breaking"]:
            print(f"  - {b}")
        print(f"NON-BREAKING ({len(result['non_breaking'])})")
        for n in result["non_breaking"]:
            print(f"  + {n}")
    return 1 if result["breaking"] else 0


# ------------------------------------------------------------------------------------- shapes
def shape(value: Any) -> Any:
    """Structure without values: types, keys, and the union of array element shapes."""
    if isinstance(value, dict):
        return {k: shape(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        elems = {json.dumps(shape(v), sort_keys=True) for v in value}
        return [json.loads(e) for e in sorted(elems)]
    return "number" if jtype(value) in ("integer", "number") else jtype(value)


def shape_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(shape(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def collect_bodies(args) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if args.config:
        cases, base = load_cases(args.config)
        for c in cases:
            out[c["name"]] = case_body(c, base, args.base_url if args.live else None)[1]
    for f in args.files or []:
        out[Path(f).stem] = load_json(f)
    if not out:
        raise InputError("give --config or response files")
    return out


def cmd_snapshot(args) -> int:
    bodies = collect_bodies(args)
    snap = {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "shapes": {k: {"sha256": shape_hash(v), "shape": shape(v)} for k, v in sorted(bodies.items())}}
    Path(args.out).write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(bodies)} shape(s) to {args.out}")
    return 0


def cmd_verify(args) -> int:
    snap = load_json(args.snapshot).get("shapes", {})
    bodies = collect_bodies(args)
    drift = 0
    for k in sorted(set(snap) | set(bodies)):
        if k not in bodies:
            print(f"MISSING  {k}  (in snapshot, not supplied)")
            drift += 1
        elif k not in snap:
            print(f"NEW      {k}  (not in snapshot; re-run snapshot to accept)")
            drift += 1
        elif snap[k]["sha256"] != shape_hash(bodies[k]):
            drift += 1
            print(f"CHANGED  {k}  {snap[k]['sha256'][:12]} -> {shape_hash(bodies[k])[:12]}")
            for line in shape_changes(snap[k]["shape"], shape(bodies[k]), "$"):
                print(f"           {line}")
        else:
            print(f"ok       {k}")
    return 1 if drift else 0


def shape_changes(old: Any, new: Any, path: str) -> List[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        out = [f"{path}.{k}: removed" for k in sorted(set(old) - set(new))]
        out += [f"{path}.{k}: added" for k in sorted(set(new) - set(old))]
        for k in sorted(set(old) & set(new)):
            out += shape_changes(old[k], new[k], f"{path}.{k}")
        return out
    if isinstance(old, list) and isinstance(new, list):
        if len(old) == 1 and len(new) == 1:
            return shape_changes(old[0], new[0], f"{path}[]")
        return [] if old == new else [f"{path}[]: element shapes changed"]
    return [] if old == new else [f"{path}: {json.dumps(old)} -> {json.dumps(new)}"]


# ---------------------------------------------------------------------------------------- mock
def synth(schema: Any, root, depth: int = 0) -> Any:
    """A minimal valid-looking value when the spec has no example."""
    schema = deref(schema, root) or {}
    if depth > 8 or not isinstance(schema, dict):
        return None
    for k in ("example", "default", "const"):
        if k in schema:
            return schema[k]
    if "enum" in schema:
        return schema["enum"][0]
    for k in ("oneOf", "anyOf", "allOf"):
        if schema.get(k):
            return synth(schema[k][0], root, depth + 1)
    t = schema.get("type")
    t = t[0] if isinstance(t, list) else t
    if t == "object" or "properties" in schema:
        return {k: synth(v, root, depth + 1) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        return [synth(schema.get("items", {}), root, depth + 1)] * max(1, schema.get("minItems", 1))
    if t == "integer":
        return int(schema.get("minimum", 1))
    if t == "number":
        return float(schema.get("minimum", 1.0))
    if t == "boolean":
        return True
    if t == "string":
        return {"date": "2026-01-01", "date-time": "2026-01-01T00:00:00Z", "email": "user@example.com",
                "uuid": "00000000-0000-4000-8000-000000000000"}.get(schema.get("format"), "string")
    return None


def example_for(media: Optional[Dict[str, Any]], root, name: Optional[str] = None) -> Any:
    if not media:
        return None
    if name and name in media.get("examples", {}):
        return deref(media["examples"][name], root).get("value")
    if "example" in media:
        return media["example"]
    if media.get("examples"):
        first = sorted(media["examples"])[0]
        return deref(media["examples"][first], root).get("value")
    return synth(media.get("schema", {}), root)


class MockServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, spec: Dict[str, Any], host: str = "127.0.0.1", port: int = 0, latency_ms: int = 0,
                 error_rate: float = 0.0, seed: Optional[int] = None, quiet: bool = False):
        self.spec, self.latency_ms, self.error_rate, self.quiet = spec, latency_ms, error_rate, quiet
        self.rng, self.rng_lock = random.Random(seed), threading.Lock()
        self.routes = [(template_regex(p), p) for p in spec["paths"]]
        super().__init__((host, port), MockHandler)

    def chance(self) -> float:
        with self.rng_lock:
            return self.rng.random()


class MockHandler(BaseHTTPRequestHandler):
    server: MockServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if not self.server.quiet:
            sys.stderr.write(json.dumps({"event": "mock.request", "line": fmt % args}) + "\n")

    def send_json(self, status: int, body: Any, extra: Optional[Dict[str, str]] = None):
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def handle_any(self):
        srv, spec = self.server, self.server.spec
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if srv.latency_ms:
            time.sleep(srv.latency_ms / 1000.0)
        path = self.path.split("?", 1)[0]
        hits = [(p.count("{"), p) for rx, p in srv.routes if rx.match(path)]
        if not hits:
            return self.send_json(404, {"error": "no such path in spec", "path": path})
        template = min(hits)[1]
        item = deref(spec["paths"][template], spec)
        op = deref(item.get(self.command.lower()), spec)
        if op is None:
            allow = ", ".join(m.upper() for m in METHODS if m in item)
            return self.send_json(405, {"error": "method not in spec"}, {"Allow": allow})
        if srv.error_rate and srv.chance() < srv.error_rate:
            return self.send_json(503, {"error": "injected failure (--error-rate)"}, {"X-Mock-Injected": "true"})
        body_spec = deref(op.get("requestBody"), spec)
        if body_spec:
            media = json_content(body_spec, spec)
            if raw:
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    return self.send_json(400, {"error": "body is not valid JSON"})
                errs = validate(payload, (media or {}).get("schema", {}), spec)
                if errs:
                    return self.send_json(400, {"error": "request does not match spec", "errors": errs})
            elif body_spec.get("required"):
                return self.send_json(400, {"error": "request body required"})
        prefer = self.headers.get("Prefer", "")
        want_code = re.search(r"code=(\d{3})", prefer)
        want_ex = re.search(r"example=([\w.-]+)", prefer)
        responses = op.get("responses", {})
        if want_code and want_code.group(1) in responses:
            code = want_code.group(1)
        else:
            codes = sorted(c for c in responses if str(c).startswith("2")) or sorted(responses)
            code = codes[0] if codes else "200"
        status = 200 if code == "default" else int(str(code).replace("XX", "00"))
        media = json_content(responses.get(code, {}), spec)
        body = example_for(media, spec, want_ex.group(1) if want_ex else None)
        self.send_json(status, body, {"X-Mock-Template": template})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any


def cmd_mock(args) -> int:
    if not 0.0 <= args.error_rate <= 1.0:
        raise InputError("--error-rate must be 0..1")
    srv = MockServer(load_spec(args.spec), args.host, args.port, args.latency_ms, args.error_rate, args.seed)
    print(f"mock serving {len(srv.spec['paths'])} path(s) on http://{args.host}:{srv.server_address[1]} "
          f"(latency {args.latency_ms} ms, error rate {args.error_rate})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


# ------------------------------------------------------------------------------- consumer side
def split_field(field: str) -> List[str]:
    """'items[].tags[]' -> ['items', '[]', 'tags', '[]']"""
    return [t for t in re.findall(r"\[\]|[^.\[\]]+", field)]


def schema_at(schema: Any, steps: List[str], root) -> Tuple[Optional[Any], bool]:
    """(schema at path or None, required-all-the-way)."""
    required = True
    for s in steps:
        schema = deref(schema, root) or {}
        if s == "[]":
            if "items" not in schema:
                return None, False
            schema = schema["items"]
            continue
        props = schema.get("properties", {})
        if s not in props:
            return None, False
        required = required and s in schema.get("required", [])
        schema = props[s]
    return deref(schema, root), required


def values_at(value: Any, steps: List[str]) -> List[Any]:
    cur = [value]
    for s in steps:
        nxt = []
        for v in cur:
            if s == "[]":
                if not isinstance(v, list):
                    return [_Missing]
                nxt.extend(v)
            elif isinstance(v, dict) and s in v:
                nxt.append(v[s])
            else:
                nxt.append(_Missing)
        cur = nxt
    return cur


class _Missing:
    pass


def cmd_verify_consumer(args) -> int:
    spec = load_spec(args.spec)
    exp = load_json(args.expectations)
    inter = exp.get("interactions") if isinstance(exp, dict) else None
    if not isinstance(inter, list) or not inter:
        raise InputError(f"{args.expectations}: needs a non-empty 'interactions' list")
    fails = 0
    print(f"consumer {exp.get('consumer', '?')} -> provider {exp.get('provider', '?')}")
    for it in inter:
        req, resp = it.get("request", {}), it.get("response", {})
        method, rpath, status = req.get("method", "GET"), req.get("path", ""), int(resp.get("status", 200))
        template = match_path(spec, rpath)
        problems: List[str] = []
        if not template:
            problems.append(f"path {rpath} not in spec")
        else:
            try:
                schema = response_schema(spec, template, method, status)
            except InputError as exc:
                problems.append(str(exc))
                schema = None
            if schema is not None:
                for field, want in sorted(resp.get("fields", {}).items()):
                    sub, required = schema_at(schema, split_field(field), spec)
                    if sub is None:
                        problems.append(f"{field}: not in provider response schema")
                        continue
                    ts = type_set(sub) if isinstance(sub, dict) else None
                    if ts and want != "any" and not covers({want}, ts):
                        problems.append(f"{field}: consumer expects {want}, spec says {sorted(ts)}")
                    if not required and field not in it.get("optional", []):
                        problems.append(f"{field}: spec does not guarantee it (not required along the path)")
        if args.live and template:
            got, body = fetch(args.base_url, rpath, method, req.get("body"))
            if got != status:
                problems.append(f"live: HTTP {got}, expected {status}")
            for field, want in sorted(resp.get("fields", {}).items()):
                for v in values_at(body, split_field(field)):
                    if v is _Missing:
                        if field not in it.get("optional", []):
                            problems.append(f"live: {field} missing")
                        break
                    if want != "any" and not type_ok(v, want):
                        problems.append(f"live: {field} is {jtype(v)}, expected {want}")
                        break
        fails += bool(problems)
        print(f"{'FAIL' if problems else 'PASS'}  {it.get('name', rpath)}  ({method.upper()} {rpath} {status})")
        for p in problems:
            print(f"        {p}")
    print(f"{len(inter) - fails}/{len(inter)} interactions satisfied")
    return 1 if fails else 0


# ---------------------------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def live(p):
        p.add_argument("--live", action="store_true")
        p.add_argument("--base-url")

    v = sub.add_parser("validate")
    v.add_argument("--spec", required=True)
    v.add_argument("--config")
    v.add_argument("--path")
    v.add_argument("--method", default="get")
    v.add_argument("--status", type=int, default=200)
    v.add_argument("files", nargs="*")
    live(v)
    d = sub.add_parser("diff")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--json", action="store_true")
    for name in ("snapshot", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--config")
        s.add_argument("files", nargs="*")
        live(s)
        if name == "snapshot":
            s.add_argument("--out", required=True)
        else:
            s.add_argument("--snapshot", required=True)
    m = sub.add_parser("mock")
    m.add_argument("--spec", required=True)
    m.add_argument("--host", default="127.0.0.1")
    m.add_argument("--port", type=int, default=8080)
    m.add_argument("--latency-ms", type=int, default=0)
    m.add_argument("--error-rate", type=float, default=0.0)
    m.add_argument("--seed", type=int)
    c = sub.add_parser("verify-consumer")
    c.add_argument("--spec", required=True)
    c.add_argument("--expectations", required=True)
    live(c)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "live", False) and not (args.base_url or "").startswith(("http://", "https://")):
            raise InputError("--live needs --base-url http(s)://...")
        return {"validate": cmd_validate, "diff": cmd_diff, "snapshot": cmd_snapshot, "verify": cmd_verify,
                "mock": cmd_mock, "verify-consumer": cmd_verify_consumer}[args.cmd](args)
    except InputError as exc:
        print(f"contract_check: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"contract_check: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
