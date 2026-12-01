"""A small, stdlib-only validator for the subset of JSON Schema that LLM output
contracts use: `type` (including a list of types), `enum`, `required`,
`additionalProperties: false`, `minimum`/`maximum`, and recursion into `properties`
and `items`.

Prefer the real `jsonschema` package when it is installed. This exists so a project
can enforce strict typing on model output with no extra dependency. Keywords it does
not know are ignored rather than failed.
"""
from __future__ import annotations

__all__ = ["validate"]

_TYPES = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "array": list,
    "object": dict,
    "boolean": bool,
    "null": type(None),
}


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


def validate(obj, schema: dict, path: str = "") -> list[str]:
    """Readable error strings for `obj` against `schema`; [] means valid.

    A required field that is present but None or "" counts as missing, which is
    stricter than JSON Schema and is what you want for model output: an empty answer
    is not an answer. To allow null, declare the field `"type": ["string", "null"]` and
    leave it out of `required`."""
    if not isinstance(schema, dict):
        return []
    errs: list[str] = []
    t = schema.get("type")
    label = path or "<root>"

    if t and not _type_ok(obj, t):
        errs.append(f"{label}: expected {t}, got {type(obj).__name__}")
        return errs

    if "enum" in schema and obj not in schema["enum"]:
        errs.append(f"{label}: {obj!r} not in {schema['enum']}")

    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            errs.append(f"{label}: {obj} below minimum {schema['minimum']}")
        if "maximum" in schema and obj > schema["maximum"]:
            errs.append(f"{label}: {obj} above maximum {schema['maximum']}")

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

    if isinstance(obj, list) and _is_type(t, "array"):
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(obj):
                errs.extend(validate(item, item_schema, f"{path}[{i}]"))

    return errs
