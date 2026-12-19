"""anthropic/tool_mode.py - force a JSON Schema through one tool on the Anthropic Messages API.

prepare(request, schema, tool_name) -> request     extract(response, tool_name) -> (value, call)

The schema becomes the input_schema of a single tool, so the model's answer arrives as tool_use
`input` (already parsed JSON) instead of free text. The root validator re-checks it anyway.

tool_choice:
    Older models accept a forced {"type": "tool", "name": ...}.
    Models listed in NO_FORCED_TOOL_CHOICE reject forced tool_choice with HTTP 400. For those this
    sends {"type": "auto"}, sets `strict: true` on the tool when the schema allows it (object with
    additionalProperties false), and adds an explicit instruction to call the tool. If the model
    answers in text anyway, extract() raises LookupError and the root extracts JSON from the text.
Override per call with request.extra["tool_choice"] if you know better for your model.
"""
import copy
import json

NO_FORCED_TOOL_CHOICE = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2",
                         "claude-mythos-5-1", "claude-mythos-5-2")


def forced_tool_choice_supported(model: str) -> bool:
    return not any(m in (model or "") for m in NO_FORCED_TOOL_CHOICE)


def _strict_ok(schema) -> bool:
    return (isinstance(schema, dict) and schema.get("type") == "object"
            and schema.get("additionalProperties") is False and "required" in schema)


def prepare(request, schema, tool_name="emit_result"):
    req = copy.deepcopy(request)
    tool = {"name": tool_name, "description": "Return the final result. The input IS the answer.",
            "input_schema": schema}
    extra = dict(req.extra or {})
    if forced_tool_choice_supported(req.model):
        extra.setdefault("tool_choice", {"type": "tool", "name": tool_name})
    else:
        extra.setdefault("tool_choice", {"type": "auto"})
        if _strict_ok(schema):
            tool["strict"] = True
        req.messages = list(req.messages) + [{"role": "user", "content":
                                              f"Give your answer by calling the {tool_name} tool exactly once."}]
    req.tools = [tool]
    req.extra = extra
    return req


def extract(response, tool_name="emit_result"):
    calls = response.get("tool_calls") if isinstance(response, dict) else getattr(response, "tool_calls", [])
    for c in calls or []:
        if c.get("name") == tool_name:
            return c.get("input"), c
    raise LookupError("no tool call; caller falls back to extract_json on the text")
