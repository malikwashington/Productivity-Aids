"""azure-openai/json_schema.py - structured output through response_format json_schema.

prepare(request, schema, name) -> request     (extract: none; the root falls back to extract_json(text))

Sets request.extra["response_format"] = {"type": "json_schema",
    "json_schema": {"name": <name>, "schema": <schema>, "strict": <bool>}}
strict is true only when the schema is an object with additionalProperties false (strict mode
rejects other schemas). The root validator always re-checks the returned text.
Also works on openai-compatible gateways that implement response_format.
"""
import copy
import re


def prepare(request, schema, name="emit_result"):
    req = copy.deepcopy(request)
    strict = isinstance(schema, dict) and schema.get("type") == "object" and schema.get("additionalProperties") is False
    extra = dict(req.extra or {})
    extra["response_format"] = {"type": "json_schema",
                                "json_schema": {"name": re.sub(r"[^A-Za-z0-9_-]", "_", name)[:64],
                                                "schema": schema, "strict": bool(strict)}}
    req.extra = extra
    return req
