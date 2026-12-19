"""anthropic/translate.py - agent_loop tools and messages <-> Anthropic Messages API shapes.

Use when driving the loop with your own Messages API client instead of ../llm-client.
    to_tools(tools)          [{name, description, input_schema}] (effect/handler/config stripped;
                             cache_control on the last tool if cache=True, for prompt caching)
    to_messages(messages)    identity: the loop's message shape IS the Messages API shape
    from_response(js)        -> {"text", "tool_calls": [{id, name, input}], "stop_reason", "usage"}
"""


def to_tools(tools, cache=False):
    out = []
    for t in tools:
        d = t.schema() if hasattr(t, "schema") else {k: t[k] for k in ("name", "description", "input_schema")}
        out.append(dict(d))
    if cache and out:
        out[-1]["cache_control"] = {"type": "ephemeral"}
    return out


def to_messages(messages):
    return messages


def from_response(js):
    text = "".join(b.get("text", "") for b in js.get("content") or [] if b.get("type") == "text")
    calls = [{"id": b["id"], "name": b["name"], "input": b.get("input") or {}}
             for b in js.get("content") or [] if b.get("type") == "tool_use"]
    u = js.get("usage") or {}
    return {"text": text, "tool_calls": calls, "stop_reason": js.get("stop_reason"),
            "usage": {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
                      "cache_read": u.get("cache_read_input_tokens", 0),
                      "cache_write": u.get("cache_creation_input_tokens", 0)}}
