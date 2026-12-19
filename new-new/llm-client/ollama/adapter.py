"""ollama/adapter.py - local models through Ollama's /api/chat, for llm_client.

build_request(Request, cfg) -> (url, headers, body)    parse_response(json) -> Response

cfg keys used: base_url (default http://localhost:11434), keep_alive (optional).
Non-streaming ("stream": false). max_tokens -> options.num_predict, temperature -> options.temperature.
Tool calls come back without ids, so ids are generated deterministically (call_<n>).
"""
import json

DEFAULT_BASE = "http://localhost:11434"


def _text(content):
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def to_messages(req):
    out = []
    if req.system:
        out.append({"role": "system", "content": req.system if isinstance(req.system, str) else _text(req.system)})
    for m in req.messages:
        role, content = m.get("role"), m.get("content")
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":
            msg = {"role": "assistant", "content": _text(content)}
            calls = [{"function": {"name": b.get("name"), "arguments": b.get("input") or {}}}
                     for b in content if b.get("type") == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        for b in content:
            if b.get("type") == "tool_result":
                c = b.get("content")
                out.append({"role": "tool", "content": c if isinstance(c, str) else _text(c)})
        t = _text(content)
        if t:
            out.append({"role": role, "content": t})
    return out


def build_request(req, cfg):
    body = {"model": req.model, "messages": to_messages(req), "stream": False,
            "options": {"num_predict": int(req.max_tokens)}}
    if req.temperature is not None:
        body["options"]["temperature"] = req.temperature
    if req.tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"],
                                                           "description": t.get("description", ""),
                                                           "parameters": t.get("input_schema") or {}}}
                         for t in req.tools]
    if cfg.get("keep_alive"):
        body["keep_alive"] = cfg["keep_alive"]
    for k, v in (req.extra or {}).items():
        body[k] = v
    url = cfg.get("base_url", DEFAULT_BASE).rstrip("/") + "/api/chat"
    return url, {"content-type": "application/json"}, body


def parse_response(js):
    if js.get("error"):
        raise LLMError(f"ollama error: {js['error']}")  # noqa: F821
    msg = js.get("message") or {}
    calls = []
    for i, tc in enumerate(msg.get("tool_calls") or []):
        fn = tc.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {"_unparsed_arguments": args}
        calls.append({"id": tc.get("id") or f"call_{i}", "name": fn.get("name"), "input": args})
    reason = js.get("done_reason")
    reason = {"stop": "end_turn", "length": "max_tokens"}.get(reason, reason)
    if calls:
        reason = "tool_use"
    usage = {"input_tokens": js.get("prompt_eval_count", 0), "output_tokens": js.get("eval_count", 0)}
    return Response(text=msg.get("content") or "", tool_calls=calls, stop_reason=reason,  # noqa: F821
                    usage=norm_usage(usage), provider="ollama", model=js.get("model", ""), raw=js)  # noqa: F821
