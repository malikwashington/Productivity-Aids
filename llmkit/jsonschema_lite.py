"""A small, stdlib-only validator for the subset of JSON Schema that LLM output
contracts use: `type` (including a list of types), `enum`, `const`, `anyOf`,
`required`, `additionalProperties: false`, `minimum`/`maximum`, and recursion into
`properties` and `items`. Plus two helpers for writing such schemas: `object_schema`
for the strict object every structured-output endpoint wants, and `strict_copy` to
drop the keywords a provider's strict mode refuses.

Prefer the real `jsonschema` package when it is installed. This exists so a project
can enforce strict typing on model output with no extra dependency. Keywords it does
not know are ignored rather than failed.
"""
from __future__ import annotations

__all__ = ["validate", "object_schema", "strict_copy", "STRICT_DROP"]

_TYPES = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "array": list,
    "object": dict,
    "boolean": bool,
    "null": type(None),
}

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


def _type_ok(value, t) -> bool:
    if isinstance(t, list):
        return any(_type_ok(value, one) for one in t)
    py_t = _TYPES.get(t)
    if py_t is None:
        return True
    # bool is an int subclass in Python; JSON Schema does not count it as a number.
    if isinstance(value, bool) and t in ("number", "integer"):
        return False
    return isinstance(value, py_t)


def _is_type(t, name: str) -> bool:
    return t == name or (isinstance(t, list) and name in t)


def _json_equal(a, b) -> bool:
    # Python says True == 1 and 1 in [True]; JSON Schema says a boolean never equals
    # a number. 1 and 1.0 are the same JSON number, so those stay equal.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return False
    return a == b


def validate(obj, schema: dict, path: str = "") -> list[str]:
    """Readable error strings for `obj` against `schema`; [] means valid.

    A required field that is present but None or "" counts as missing, which is
    stricter than JSON Schema and is what you want for model output: an empty answer
    is not an answer. To allow null, declare the field `"type": ["string", "null"]` and
    leave it out of `required`.

    `anyOf` passes when any branch has no errors; when none does, the one error names
    each branch's first problem, so a reply that missed every shape says how."""
    if not isinstance(schema, dict):
        return []
    errs: list[str] = []
    t = schema.get("type")
    label = path or "<root>"

    if t and not _type_ok(obj, t):
        errs.append(f"{label}: expected {t}, got {type(obj).__name__}")
        return errs

    if "const" in schema and not _json_equal(obj, schema["const"]):
        errs.append(f"{label}: {obj!r} is not {schema['const']!r}")

    if "enum" in schema and not any(_json_equal(obj, v) for v in schema["enum"]):
        errs.append(f"{label}: {obj!r} not in {schema['enum']}")

    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            errs.append(f"{label}: {obj} below minimum {schema['minimum']}")
        if "maximum" in schema and obj > schema["maximum"]:
            errs.append(f"{label}: {obj} above maximum {schema['maximum']}")

    branches = schema.get("anyOf")
    if isinstance(branches, list) and branches:
        found = [validate(obj, branch, path) for branch in branches]
        if all(found):
            reasons = "; ".join(f"[{i}] {e[0]}" for i, e in enumerate(found))
            errs.append(f"{label}: matches no anyOf branch ({reasons})")

    if isinstance(obj, dict) and (t is None or _is_type(t, "object")):
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for k in schema.get("required", []):
            if k not in obj or obj[k] in (None, ""):
                errs.append(f"missing required field: {path}.{k}" if path
                            else f"missing required field: {k}")
        for k, v in obj.items():
            where = f"{path}.{k}" if path else k
            if k in props:
                errs.extend(validate(v, props[k], where))
            elif extra is False:
                errs.append(f"unexpected field: {where}")
            elif isinstance(extra, dict):
                errs.extend(validate(v, extra, where))

    if isinstance(obj, list) and (t is None or _is_type(t, "array")):
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(obj):
                errs.extend(validate(item, item_schema, f"{path}[{i}]"))

    return errs


def object_schema(_properties: dict | None = None, **properties) -> dict:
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
