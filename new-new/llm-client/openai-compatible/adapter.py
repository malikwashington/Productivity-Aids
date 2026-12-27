"""openai-compatible/adapter.py - chat completions (POST <base_url>/chat/completions) for llm_client.

For gateways, vLLM, local inference servers and anything else that speaks the chat-completions shape.
build_request(Request, cfg) -> (url, headers, body)    parse_response(json) -> Response

cfg keys used: base_url (required, e.g. https://gateway.example.com/v1), api_key_env (optional;
no key = no Authorization header), max_tokens_field (default "max_tokens"; some servers want
"max_completion_tokens"), extra_headers (optional, non-secret).

Translation from the neutral (Messages-shaped) request:
    system               -> {"role": "system"} first message
    text blocks          -> content string (joined)
    assistant tool_use   -> assistant.tool_calls[{id, type: function, function{name, arguments(JSON)}}]
    user tool_result     -> one {"role": "tool", tool_call_id, content} message each
    tools                -> [{"type": "function", "function": {name, description, parameters}}]
azure-openai/ reuses to_messages(), to_tools() and parse_response() from this file.
"""
import json
import os


def _text_of(content):
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
        elif isinstance(b, str):
            parts.append(b)
    return "".join(parts)


def _system_text(system):
    if system is None:
        return None
    return system if isinstance(system, str) else _text_of(system)


def to_messages(req):
    out = []
    sys_text = _system_text(req.system)
    if sys_text:
        out.append({"role": "system", "content": sys_text})
    for m in req.messages:
        role, content = m.get("role"), m.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        blocks = content or []
        if role == "assistant":
            calls = [{"id": b.get("id"), "type": "function",
                      "function": {"name": b.get("name"),
                                   "arguments": json.dumps(b.get("input") or {}, sort_keys=True)}}
                     for b in blocks if b.get("type") == "tool_use"]
            msg = {"role": "assistant", "content": _text_of(blocks) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        text = _text_of([b for b in blocks if b.get("type") == "text"])
        for b in blocks:
            if b.get("type") == "tool_result":
                c = b.get("content")
                c = c if isinstance(c, str) else _text_of(c)
                if b.get("is_error"):
                    c = "ERROR: " + c
                out.append({"role": "tool", "tool_call_id": b.get("tool_use_id"), "content": c})
        if text:
            out.append({"role": role, "content": text})
    return out


def to_tools(tools):
    if not tools:
        return None
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object"}}}
            for t in tools]


def build_body(req, cfg, include_model=True):
    body = {"messages": to_messages(req), cfg.get("max_tokens_field", "max_tokens"): int(req.max_tokens)}
    if include_model:
        body["model"] = req.model
    tools = to_tools(req.tools)
    if tools:
        body["tools"] = tools
    if req.temperature is not None:
        body["temperature"] = req.temperature
    for k, v in (req.extra or {}).items():
        body[k] = v
    return body


def build_request(req, cfg):
    base = cfg.get("base_url")
    if not base:
        raise LLMError("openai-compatible: cfg.base_url is required")  # noqa: F821
    headers = {"content-type": "application/json"}
    headers.update(cfg.get("extra_headers") or {})
    env = cfg.get("api_key_env")
    if env:
        key = os.environ.get(env)
        if not key:
            raise LLMError(f"openai-compatible: env var {env} is not set")  # noqa: F821
        headers["Authorization"] = f"Bearer {key}"
    return base.rstrip("/") + "/chat/completions", headers, build_body(req, cfg)


STOP_MAP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use",
            "content_filter": "refusal", "function_call": "tool_use"}


def parse_response(js, provider="openai-compatible"):
    if "error" in js and not js.get("choices"):
        raise LLMError(f"{provider} error: {js['error']}")  # noqa: F821
    choice = (js.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments") or "{}"
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            parsed = {"_unparsed_arguments": args}
        calls.append({"id": tc.get("id"), "name": fn.get("name"), "input": parsed})
    u = js.get("usage") or {}
    # cached_tokens only when the provider reports it: absent means "not reported", not a miss.
    # Chat Completions reports no cache writes.
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
    usage = {"input_tokens": max(0, (u.get("prompt_tokens") or 0) - (cached or 0)),
             "output_tokens": u.get("completion_tokens", 0), "cache_read": cached}
    fr = choice.get("finish_reason")
    return Response(text=msg.get("content") or "", tool_calls=calls,  # noqa: F821
                    stop_reason=STOP_MAP.get(fr, fr), usage=norm_usage(usage),  # noqa: F821
                    provider=provider, model=js.get("model", ""), raw=js)
