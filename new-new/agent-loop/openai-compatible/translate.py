"""openai-compatible/translate.py - agent_loop tools and messages <-> chat-completions shapes.

Use for gateways / vLLM / Azure OpenAI when not going through ../llm-client.
    to_tools(tools)               [{"type": "function", "function": {name, description, parameters}}]
    to_messages(messages, system) assistant tool_use -> tool_calls; user tool_result -> role "tool"
    from_response(js)             -> {"text", "tool_calls": [{id, name, input}], "stop_reason", "usage"}
"""
import json


def to_tools(tools):
    out = []
    for t in tools:
        d = t.schema() if hasattr(t, "schema") else t
        out.append({"type": "function", "function": {"name": d["name"], "description": d.get("description", ""),
                                                     "parameters": d["input_schema"]}})
    return out


def _text(content):
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if b.get("type") == "text")


def to_messages(messages, system=None):
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append({"role": m["role"], "content": c})
        elif m["role"] == "assistant":
            msg = {"role": "assistant", "content": _text(c) or None}
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                     for b in c if b.get("type") == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            for b in c:
                if b.get("type") == "tool_result":
                    body = b["content"] if isinstance(b["content"], str) else _text(b["content"])
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": ("ERROR: " + body) if b.get("is_error") else body})
            if _text(c):
                out.append({"role": "user", "content": _text(c)})
    return out


def from_response(js):
    ch = (js.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    calls = []
    for tc in msg.get("tool_calls") or []:
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
        except ValueError:
            args = {"_unparsed_arguments": tc["function"].get("arguments")}
        calls.append({"id": tc.get("id"), "name": tc["function"]["name"], "input": args})
    u = js.get("usage") or {}
    fr = ch.get("finish_reason")
    return {"text": msg.get("content") or "", "tool_calls": calls,
            "stop_reason": {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens"}.get(fr, fr),
            "usage": {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0),
                      "cache_read": 0, "cache_write": 0}}
