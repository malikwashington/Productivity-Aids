"""anthropic/adapter.py - Anthropic Messages API (POST /v1/messages) for llm_client.

build_request(Request, cfg) -> (url, headers, body)    parse_response(json) -> Response

cfg keys used: base_url (default https://api.anthropic.com), api_key_env (default ANTHROPIC_API_KEY),
anthropic_version (default 2023-06-01), anthropic_beta (optional list or comma string).

The neutral message shape IS the Messages API shape, so messages, system blocks and tools pass
through untouched - including any `cache_control` markers (prompt caching). Request.extra is merged
into the body (tool_choice, output_config, thinking ...). Request.metadata is NOT sent.
Bedrock and Vertex reuse body_for() and parse_response() from this file.
"""
import os

DEFAULT_BASE = "https://api.anthropic.com"


def body_for(req, include_model=True):
    body = {"max_tokens": int(req.max_tokens), "messages": req.messages}
    if include_model:
        body["model"] = req.model
    if req.system is not None:
        body["system"] = req.system           # str, or list of text blocks with cache_control
    if req.tools:
        body["tools"] = [{k: v for k, v in t.items() if k not in ("effect", "handler")}
                         for t in req.tools]
    if req.temperature is not None:
        body["temperature"] = req.temperature
    for k, v in (req.extra or {}).items():
        body[k] = v
    return body


def build_request(req, cfg):
    env = cfg.get("api_key_env", "ANTHROPIC_API_KEY")
    key = os.environ.get(env)
    if not key:
        raise LLMError(f"anthropic: env var {env} is not set")  # noqa: F821 (injected)
    headers = {"x-api-key": key,
               "anthropic-version": cfg.get("anthropic_version", "2023-06-01"),
               "content-type": "application/json"}
    beta = cfg.get("anthropic_beta")
    if beta:
        headers["anthropic-beta"] = beta if isinstance(beta, str) else ",".join(beta)
    url = cfg.get("base_url", DEFAULT_BASE).rstrip("/") + "/v1/messages"
    return url, headers, body_for(req)


def parse_response(js):
    if js.get("type") == "error":
        raise LLMError(f"anthropic error: {js.get('error')}")  # noqa: F821
    texts, calls = [], []
    for block in js.get("content") or []:
        t = block.get("type")
        if t == "text":
            texts.append(block.get("text", ""))
        elif t == "tool_use":
            calls.append({"id": block.get("id"), "name": block.get("name"),
                          "input": block.get("input") or {}})
    u = js.get("usage") or {}
    # Cache counts only when reported: an absent cache_read is "not reported", not a miss.
    # cache_write is every write; the 1-hour part (usage.cache_creation) bills at its own rate.
    usage = {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
             "cache_read": u.get("cache_read_input_tokens"),
             "cache_write": u.get("cache_creation_input_tokens"),
             "cache_write_1h": (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens")}
    return Response(text="".join(texts), tool_calls=calls, stop_reason=js.get("stop_reason"),  # noqa: F821
                    usage=norm_usage(usage), provider="anthropic", model=js.get("model", ""),  # noqa: F821
                    raw=js)
