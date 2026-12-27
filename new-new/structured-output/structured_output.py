#!/usr/bin/env python3
"""structured_output.py - get JSON out of a model that actually matches a schema, or fail loudly.

Answers "is this model output the shape my pipeline expects, and if not, can the model fix it
itself?". Three parts, all stdlib:

    validate(instance, schema)    JSON Schema subset; every error has a JSON-pointer path
    extract_json(text)            fenced block -> whole text -> first balanced {...}/[...] (string-aware)
                                  -> the same again with trailing commas stripped; with envelope_key the
                                  object starting at the first {"<key>" is tried first
    call_structured(client, request, schema, max_repairs=2)
                                  calls the model, validates, and re-asks with the EXACT validation
                                  errors until it passes or the repair budget runs out

Supported keywords: type, required, properties, additionalProperties, enum, const, minimum, maximum,
exclusiveMinimum, exclusiveMaximum, minLength, maxLength, pattern, items, minItems, maxItems, minProperties,
uniqueItems, oneOf, anyOf, allOf, local $ref ("#/..."), $defs/definitions. Anything else is NOT enforced -
unsupported_keywords(schema) lists them so you never assume a check that is not there.

Vendor strategies (the root validator always re-checks their output):
    anthropic/tool_mode.py        the schema as a single tool's input_schema
    azure-openai/json_schema.py   response_format {"type": "json_schema", ...}

Usage:
    python structured_output.py validate --schema schema.json file.json [--extract]
    python structured_output.py extract  file.txt

Exit codes: 0 valid, 1 invalid (errors printed one per line), 2 bad input (unreadable, not JSON,
bad schema).
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
SUPPORTED = {"type", "required", "properties", "additionalProperties", "enum", "const", "minimum",
             "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern",
             "items", "minItems", "maxItems", "minProperties", "uniqueItems", "oneOf", "anyOf", "allOf",
             "$ref", "$defs", "definitions", "$schema", "$id", "title", "description", "default", "examples",
             "$comment"}
TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


class SchemaError(ValueError):
    pass


class ExtractError(ValueError):
    pass


class StructuredOutputError(Exception):
    def __init__(self, msg, errors=None, attempts=0, last_text=""):
        super().__init__(msg)
        self.errors, self.attempts, self.last_text = errors or [], attempts, last_text


# --------------------------------------------------------------------------------------- validator
def ptr_escape(part) -> str:
    return str(part).replace("~", "~0").replace("/", "~1")


def resolve_ref(ref: str, root: dict):
    if not ref.startswith("#"):
        raise SchemaError(f"only local $ref is supported, got {ref!r}")
    node = root
    for raw in [p for p in ref[1:].split("/") if p]:
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise SchemaError(f"$ref {ref!r} does not resolve")
    return node


def _is_type(v, t: str) -> bool:
    if t == "object":
        return isinstance(v, dict)
    if t == "array":
        return isinstance(v, list)
    if t == "string":
        return isinstance(v, str)
    if t == "boolean":
        return isinstance(v, bool)
    if t == "null":
        return v is None
    if t == "integer":
        return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    raise SchemaError(f"unknown type {t!r}")


def _tname(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    return {float: "number", str: "string", list: "array", dict: "object"}.get(type(v), type(v).__name__)


def _json_equal(a, b) -> bool:
    """JSON Schema equality: a bool never equals a number, 1 equals 1.0, recursive in lists and dicts."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _is_empty(v) -> bool:
    return v is None or v == "" or (isinstance(v, (list, dict)) and not v)


def _accepts_empty(sub, value, root, _depth: int = 0) -> bool:
    """True when the property's own schema explicitly accepts this empty value: an enum or const
    containing it, "null" in type (for None), or minLength / minItems / minProperties written as 0."""
    if _depth > 64 or not isinstance(sub, dict):
        return False
    if "$ref" in sub:
        try:
            if _accepts_empty(resolve_ref(sub["$ref"], root), value, root, _depth + 1):
                return True
        except SchemaError:
            return False
    for key in ("anyOf", "oneOf"):
        if isinstance(sub.get(key), list) and any(
                _accepts_empty(b, value, root, _depth + 1) for b in sub[key]):
            return True
    branches = sub.get("allOf")
    if isinstance(branches, list) and any(_accepts_empty(b, value, root, _depth + 1) for b in branches):
        try:
            if all(not validate(value, b, root, "", _depth + 1) for b in branches):
                return True
        except SchemaError:
            return False
    if "enum" in sub and any(_json_equal(value, v) for v in sub["enum"]):
        return True
    if "const" in sub and _json_equal(value, sub["const"]):
        return True
    if value is None:
        t = sub.get("type")
        return t == "null" or (isinstance(t, list) and "null" in t)
    key = {str: "minLength", list: "minItems", dict: "minProperties"}[type(value)]
    return key in sub and sub[key] == 0 and not isinstance(sub[key], bool)


def validate(instance, schema, root=None, path: str = "", _depth: int = 0) -> List[Dict[str, str]]:
    """Return [] when valid, else [{"path": "/json/pointer", "message": "..."}].

    A required property whose value is empty (None, "", [] or {}) is reported as missing, unless that
    property's own schema explicitly accepts the value (see _accepts_empty). There is no flag: an empty
    answer is not an answer, for model output and tool arguments alike."""
    root = schema if root is None else root
    if _depth > 64:
        raise SchemaError("schema recursion deeper than 64 ($ref cycle?)")
    if schema is True or schema == {}:
        return []
    if schema is False:
        return [{"path": path or "/", "message": "no value is allowed here"}]
    if not isinstance(schema, dict):
        raise SchemaError(f"schema at {path or '/'} must be an object or boolean")
    errs: List[Dict[str, str]] = []
    at = path or "/"

    def err(msg, p=None):
        errs.append({"path": p or at, "message": msg})

    if "$ref" in schema:
        errs += validate(instance, resolve_ref(schema["$ref"], root), root, path, _depth + 1)
    t = schema.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        for x in ts:
            if x not in TYPES:
                raise SchemaError(f"unknown type {x!r}")
        if not any(_is_type(instance, x) for x in ts):
            err(f"expected {' or '.join(ts)}, got {_tname(instance)}")
            return errs
    if "enum" in schema and not any(_json_equal(instance, v) for v in schema["enum"]):
        err(f"value {json.dumps(instance)[:60]} is not one of {json.dumps(schema['enum'])[:120]}")
    if "const" in schema and not _json_equal(instance, schema["const"]):
        err(f"must equal {json.dumps(schema['const'])[:80]}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            err(f"{instance} is less than minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            err(f"{instance} is greater than maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            err(f"{instance} must be greater than {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            err(f"{instance} must be less than {schema['exclusiveMaximum']}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            err(f"string shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            err(f"string longer than maxLength {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            err(f"string does not match pattern {schema['pattern']!r}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            err(f"array has fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            err(f"array has more than maxItems {schema['maxItems']}")
        if schema.get("uniqueItems") is True and any(
                _json_equal(instance[i], instance[j])
                for i in range(len(instance)) for j in range(i + 1, len(instance))):
            err("array items are not unique")
        if isinstance(schema.get("items"), (dict, bool)):
            for i, item in enumerate(instance):
                errs += validate(item, schema["items"], root, f"{path}/{i}", _depth + 1)
    if isinstance(instance, dict):
        props = schema.get("properties") or {}
        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            err(f"object has fewer than minProperties {schema['minProperties']}")
        missing = set()
        for k in schema.get("required") or []:
            if k not in instance or (_is_empty(instance[k])
                                     and not _accepts_empty(props.get(k), instance[k], root)):
                missing.add(k)
                err(f"missing required property {k!r}")
        for k, v in instance.items():
            p = f"{path}/{ptr_escape(k)}"
            if k in missing:
                continue
            if k in props:
                errs += validate(v, props[k], root, p, _depth + 1)
            else:
                ap = schema.get("additionalProperties", True)
                if ap is False:
                    err(f"additional property {k!r} is not allowed", p)
                elif isinstance(ap, dict):
                    errs += validate(v, ap, root, p, _depth + 1)
    for sub in schema.get("allOf") or []:
        errs += validate(instance, sub, root, path, _depth + 1)
    if "anyOf" in schema:
        found = [validate(instance, s, root, path, _depth + 1) for s in schema["anyOf"]]
        if not any(not f for f in found):
            why = "; ".join(f"[{i}] {f[0]['message']}" for i, f in enumerate(found) if f)
            err("does not match any schema in anyOf" + (f" ({why})" if why else ""))
    if "oneOf" in schema:
        n = sum(1 for s in schema["oneOf"] if not validate(instance, s, root, path, _depth + 1))
        if n != 1:
            err(f"must match exactly one schema in oneOf (matched {n})")
    return errs


def unsupported_keywords(schema, path: str = "") -> List[str]:
    """Keywords present in the schema that this validator does NOT enforce."""
    out: List[str] = []
    if isinstance(schema, dict):
        for k, v in schema.items():
            if k not in SUPPORTED:
                out.append(f"{path or '/'}: {k}")
            if k in ("properties", "$defs", "definitions") and isinstance(v, dict):
                for name, sub in v.items():
                    out += unsupported_keywords(sub, f"{path}/{k}/{ptr_escape(name)}")
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                out += unsupported_keywords(v, f"{path}/{k}")
            elif k in ("oneOf", "anyOf", "allOf") and isinstance(v, list):
                for i, sub in enumerate(v):
                    out += unsupported_keywords(sub, f"{path}/{k}/{i}")
    return out


# Keywords a provider's structured-output endpoint refuses. validate() cannot evaluate most of
# them for a reply either, so a schema using one is stopped before anything is sent rather than
# accepted on a check that would pass a reply the schema forbids. anyOf, const and enum are fine.
PROVIDER_UNSUPPORTED = {
    "anthropic": frozenset({"oneOf", "allOf", "not", "$ref", "$defs", "prefixItems",
                            "if", "then", "else"}),
}

# Where a schema holds further schemas; anything else (enum values, property names in
# `required`) is data and may legitimately be spelled like a keyword.
_PROVIDER_NAMED = ("properties", "patternProperties", "dependentSchemas", "definitions")
_PROVIDER_ONE = ("additionalProperties", "contains", "propertyNames", "additionalItems",
                 "unevaluatedProperties", "unevaluatedItems")


def check_provider_schema(schema, provider: str, path: str = "") -> List[str]:
    """Problems that stop `schema` being sent to `provider`, each naming where it is; [] when it can
    go (also for a provider with no entry in PROVIDER_UNSUPPORTED). A schema is a dict or a boolean."""
    unsupported = PROVIDER_UNSUPPORTED.get(provider, frozenset())
    label = path or "<root>"
    if isinstance(schema, bool):
        return []
    if not isinstance(schema, dict):
        return [f"{label}: a schema must be an object or a boolean, not {type(schema).__name__}"]
    problems = [f"{label}: unsupported keyword {key}" for key in schema if key in unsupported]

    def sub(child, where):
        return check_provider_schema(child, provider, where)

    for key in _PROVIDER_NAMED:
        named = schema.get(key, {})
        if isinstance(named, dict):
            for name, child in named.items():
                problems += sub(child, f"{path}.{key}.{name}")
    for key in _PROVIDER_ONE:
        if key in schema:
            problems += sub(schema[key], f"{path}.{key}")
    items = schema.get("items")
    if items is not None:
        children = items if isinstance(items, list) else [items]
        for i, child in enumerate(children):
            problems += sub(child, f"{path}.items" + (f"[{i}]" if isinstance(items, list) else ""))
    dependencies = schema.get("dependencies", {})
    if isinstance(dependencies, dict):
        for name, dep in dependencies.items():
            if isinstance(dep, (dict, bool)):
                problems += sub(dep, f"{path}.dependencies.{name}")
    branches = schema.get("anyOf", [])
    if isinstance(branches, list):
        for i, child in enumerate(branches):
            problems += sub(child, f"{path}.anyOf[{i}]")
    return problems


def format_errors(errs) -> str:
    return "\n".join(f"- {e['path']}: {e['message']}" for e in errs)


# --------------------------------------------------------------------------------------- schema helpers
# Length and pattern constraints that strict structured-output modes have refused.
# Which keywords a provider rejects differs between providers and over time, so pass
# your own `drop` when it differs; the dropped constraints can still be checked
# locally with `validate` against the original schema.
STRICT_DROP = ("minLength", "minItems", "pattern")

# Keywords whose value is one subschema, a list of them, or a map of name -> subschema.
# Everything else (enum, const, required, default, examples...) is data and is copied
# untouched, so a property or enum value that happens to be spelled like a keyword
# survives.
_ONE = ("items", "additionalProperties", "not", "contains", "propertyNames", "if",
        "then", "else", "additionalItems", "unevaluatedItems", "unevaluatedProperties")
_MANY = ("anyOf", "allOf", "oneOf", "prefixItems")
_NAMED = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")


def object_schema(_properties: Optional[dict] = None, **properties) -> dict:
    """A strict object schema: every property required, no others allowed. That is the
    shape strict structured-output modes demand of every object, nested ones too.

    `object_schema(score={"type": "integer"}, note={"type": "string"})`. Pass a dict
    first for property names that are not Python identifiers or clash with this
    function's own argument."""
    props = dict(_properties or {}, **properties)
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


def strict_copy(schema, drop=STRICT_DROP):
    """A deep copy of `schema` without the keywords in `drop`, wherever a subschema
    can hold them. The original is untouched, so you can send the copy and still
    validate the reply against the original.

    Only schema positions are cleaned: a property named "pattern", or an enum value
    that is a dict with a "minLength" key, is data and is kept."""
    drop = frozenset(drop)

    def clean(node):
        if not isinstance(node, dict):
            return node
        out = {}
        for key, value in node.items():
            if key in drop:
                continue
            if key in _NAMED and isinstance(value, dict):
                out[key] = {name: clean(sub) for name, sub in value.items()}
            elif key in _MANY and isinstance(value, list):
                out[key] = [clean(sub) for sub in value]
            elif key in _ONE:
                out[key] = ([clean(sub) for sub in value] if isinstance(value, list)
                            else clean(value))
            else:
                out[key] = _copy(value)
        return out

    return clean(schema)


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


# --------------------------------------------------------------------------------------- extraction
FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_-]*)[ \t]*\r?\n(.*?)```", re.S)


def strip_trailing_commas(s: str) -> str:
    out, i, n, in_str = [], 0, len(s), False
    while i < n:
        ch = s[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(s[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch == ",":
            j = i + 1
            while j < n and s[j] in " \t\r\n":
                j += 1
            if j < n and s[j] in "}]":
                i += 1
                continue
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _balanced_at(text: str, start: int) -> Optional[str]:
    """The balanced {...} or [...] span opening at `start`, or None if it is cut off or mismatched."""
    stack, in_str, i = [], False, start
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]":
            if not stack or stack.pop() != c:
                return None
            if not stack:
                return text[start:i + 1]
        i += 1
    return None


def balanced_candidates(text: str, limit: int = 50):
    """Yield substrings that are balanced {...} or [...] spans, ignoring brackets inside strings."""
    yielded = 0
    for start, ch in enumerate(text):
        if ch not in "{[":
            continue
        span = _balanced_at(text, start)
        if span is not None:
            yield span
            yielded += 1
        if yielded >= limit:
            return


def extract_json(text: str, *, envelope_key: Optional[str] = None) -> Any:
    """The JSON value in model text that may also hold prose or fences. With `envelope_key`, the balanced
    object starting at the first `{"<key>"` is tried before the other candidates, because the first `{` in
    a reply is often an echoed schema or example. Raises ExtractError."""
    if not isinstance(text, str) or not text.strip():
        raise ExtractError("no text to extract JSON from")
    anchored = []
    if envelope_key:
        at = text.find('{"' + envelope_key + '"')
        span = _balanced_at(text, at) if at != -1 else None
        if span is not None:
            anchored.append(span)
    candidates = anchored + [m.group(2) for m in FENCE.finditer(text) if m.group(1).lower() in ("", "json", "jsonc")]
    candidates.append(text.strip())
    for lenient in (False, True):
        for c in candidates:
            try:
                return json.loads(strip_trailing_commas(c) if lenient else c)
            except ValueError:
                pass
        for c in balanced_candidates(text):
            try:
                return json.loads(strip_trailing_commas(c) if lenient else c)
            except ValueError:
                pass
    raise ExtractError("no parseable JSON object or array found in the text")


# --------------------------------------------------------------------------------------- calling
def _load_vendor(rel: str, name: str):
    p = HERE / rel
    spec = importlib.util.spec_from_file_location(name, str(p))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _get(o, k, default=None):
    return o.get(k, default) if isinstance(o, dict) else getattr(o, k, default)


class StructuredResult:
    def __init__(self, value, attempts, responses, error_history):
        self.value, self.attempts, self.responses, self.error_history = value, attempts, responses, error_history


def _append_user_text(req, text: str):
    req.messages = list(req.messages) + [{"role": "user", "content": text}]


def call_structured(client, request, schema: dict, max_repairs: int = 2, strategy: str = "text",
                    tool_name: str = "emit_result") -> StructuredResult:
    """strategy: text | anthropic-tool | azure-json-schema. `request` is an llm_client.Request (or
    anything with the same attributes); it is copied, never mutated."""
    req = copy.deepcopy(request)
    vendor = None
    if strategy == "anthropic-tool":
        problems = check_provider_schema(schema, "anthropic")
        if problems:
            raise SchemaError("schema refused before sending: " + "; ".join(problems))
        vendor = _load_vendor("anthropic/tool_mode.py", "so_anthropic_tool_mode")
        req = vendor.prepare(req, schema, tool_name)
    elif strategy == "azure-json-schema":
        vendor = _load_vendor("azure-openai/json_schema.py", "so_azure_json_schema")
        req = vendor.prepare(req, schema, tool_name)
    elif strategy == "text":
        last = req.messages[-1] if req.messages else None
        instruction = ("Respond with only a JSON value that validates against this JSON Schema, "
                       "with no prose:\n" + json.dumps(schema, sort_keys=True))
        if last and last.get("role") == "user" and isinstance(last.get("content"), str):
            req.messages = list(req.messages[:-1]) + [{"role": "user",
                                                       "content": last["content"] + "\n\n" + instruction}]
        else:
            _append_user_text(req, instruction)
    else:
        raise ValueError(f"unknown strategy {strategy!r}")
    responses, history = [], []
    for attempt in range(1, max_repairs + 2):
        resp = client.call(req)
        responses.append(resp)
        text = _get(resp, "text", "") or ""
        call = None
        try:
            try:
                if vendor is None or not hasattr(vendor, "extract"):
                    raise LookupError
                value, call = vendor.extract(resp, tool_name)
            except LookupError:
                value = extract_json(text)
            errs = validate(value, schema)
        except ExtractError as e:
            value, errs = None, [{"path": "/", "message": f"not JSON: {e}"}]
        history.append(errs)
        if not errs:
            return StructuredResult(value, attempt, responses, history)
        if attempt > max_repairs:
            break
        feedback = ("Your previous output failed schema validation with these errors:\n"
                    + format_errors(errs) + "\nReturn the corrected result only.")
        if call is not None:
            req.messages = list(req.messages) + [
                {"role": "assistant", "content": ([{"type": "text", "text": text}] if text else []) +
                    [{"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["input"]}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call["id"],
                                              "is_error": True, "content": feedback}]}]
        else:
            req.messages = list(req.messages) + [{"role": "assistant", "content": text or "(empty)"}]
            _append_user_text(req, feedback)
    raise StructuredOutputError(f"output still invalid after {len(responses)} attempt(s)",
                                errors=history[-1], attempts=len(responses), last_text=text)


# --------------------------------------------------------------------------------------- CLI
def _read_json(p: str, what: str):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except OSError as e:
        raise SchemaError(f"cannot read {what} {p}: {e}")
    except ValueError as e:
        raise SchemaError(f"{what} {p} is not valid JSON: {e}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JSON Schema subset validator and JSON extractor.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--schema", required=True)
    v.add_argument("file")
    v.add_argument("--extract", action="store_true", help="the file is model text; extract the JSON first")
    e = sub.add_parser("extract")
    e.add_argument("file")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "extract":
            print(json.dumps(extract_json(Path(a.file).read_text(encoding="utf-8")), indent=2))
            return 0
        schema = _read_json(a.schema, "schema")
        for kw in unsupported_keywords(schema):
            print(f"warning: not enforced: {kw}", file=sys.stderr)
        if a.extract:
            instance = extract_json(Path(a.file).read_text(encoding="utf-8"))
        else:
            instance = _read_json(a.file, "instance")
        errs = validate(instance, schema)
    except (SchemaError, ExtractError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    for x in errs:
        print(f"{x['path']}: {x['message']}")
    if not errs:
        print("valid")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
