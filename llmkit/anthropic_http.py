"""Calling the Anthropic Messages API for structured output, with no SDK.

`MessagesClient(...).call(model, system, user, schema)` sends one request with
`output_config.format` set to the JSON schema, and returns a dict instead of raising:

    {"status": "ok" | "unscored" | "failed", "value": ..., "reason": str | None,
     "usage": {...}, "cost_usd": str | None, "seconds": float | None}

"ok" means the reply ended normally (`stop_reason` "end_turn"), its text blocks
joined parse as JSON and the value passes `structured_output.validate` against the
schema. "unscored" means a 200 reply that is not usable: another stop reason, text
that is not JSON, or a value of the wrong shape; its usage and cost are still
reported, because the call was billed. "failed" means nothing usable came back:
the transport raised, the status was not 200, or the schema was refused before
sending. A pipeline can count and log all three without a try/except around every
call.

The schema is checked before anything is sent (`check_schema`). Keywords this client
refuses (`oneOf`, `allOf`, `not`, `$ref`, `$defs`, `prefixItems`, `if`/`then`/`else`)
are ones the local shape check cannot evaluate, so a reply could pass here while
breaking the schema. `anyOf`, `const` and `enum` are checked. For length and pattern
constraints a strict endpoint refuses, send `structured_output.strict_copy(schema)` and
validate against the original yourself.

The key comes from the environment only (`ANTHROPIC_API_KEY`, or the variable named
by `key_env`), read when the client is built so a missing key fails before any work.
It is never put in a reason, a repr or an exception message. The default transport
does not follow redirects, so the key header never goes to another host.

`transport(url, headers, body, timeout) -> (status, body bytes)` and `clock` are
seams for tests. Costs come from `pricing` with a table from `pricing.load_prices`;
an Anthropic usage block bills cache reads at `cached_input` and cache writes at the
entry's `cache_write` rate (see `pricing`).
"""
from __future__ import annotations

import http.client
import json
import math
import os
import time
import urllib.error
import urllib.request

from llmkit._kit import pricing as _pricing, structured_output
from llmkit.runners import Runner, RunnerError

pricing = _pricing()

__all__ = ["MESSAGES_URL", "API_VERSION", "UNSUPPORTED_KEYWORDS", "check_schema",
           "post_json", "MessagesClient"]

MESSAGES_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
UNSUPPORTED_KEYWORDS = frozenset({"oneOf", "allOf", "not", "$ref", "$defs",
                                  "prefixItems", "if", "then", "else"})
_MAX_BODY = 8 * 1024 * 1024

# Where a schema holds further schemas; anything else (enum values, property names in
# `required`) is data and may legitimately be spelled like a keyword.
_NAMED = ("properties", "patternProperties", "dependentSchemas", "definitions")
_ONE = ("additionalProperties", "contains", "propertyNames", "additionalItems",
        "unevaluatedProperties", "unevaluatedItems")


def check_schema(schema, path: str = "") -> list:
    """Problems that stop `schema` being sent, each naming where it is; [] when it can
    go. A schema is a dict or a boolean."""
    label = path or "<root>"
    if isinstance(schema, bool):
        return []
    if not isinstance(schema, dict):
        return [f"{label}: a schema must be an object or a boolean, "
                f"not {type(schema).__name__}"]
    problems = [f"{label}: unsupported keyword {key}" for key in schema
                if key in UNSUPPORTED_KEYWORDS]
    for key in _NAMED:
        named = schema.get(key, {})
        if isinstance(named, dict):
            for name, sub in named.items():
                problems += check_schema(sub, f"{path}.{key}.{name}")
    for key in _ONE:
        if key in schema:
            problems += check_schema(schema[key], f"{path}.{key}")
    items = schema.get("items")
    if items is not None:
        subs = items if isinstance(items, list) else [items]
        for i, sub in enumerate(subs):
            problems += check_schema(sub, f"{path}.items" + (f"[{i}]" if
                                                             isinstance(items, list) else ""))
    dependencies = schema.get("dependencies", {})
    if isinstance(dependencies, dict):
        for name, dep in dependencies.items():
            if isinstance(dep, (dict, bool)):
                problems += check_schema(dep, f"{path}.dependencies.{name}")
    branches = schema.get("anyOf", [])
    if isinstance(branches, list):
        for i, sub in enumerate(branches):
            problems += check_schema(sub, f"{path}.anyOf[{i}]")
    return problems


class _NoRedirect(urllib.request.HTTPErrorProcessor):
    # Hand every response back as it is, before urllib can follow a redirect (and take
    # the key header with it) or turn a status into an exception.
    def http_response(self, request, response):
        return response

    https_response = http_response


def post_json(url: str, headers: dict, body: bytes, timeout: float) -> tuple:
    """POST `body` and return (status, response bytes) for any status, redirects
    included. Raises OSError (TimeoutError on a timeout) when no response arrives or
    the body is over 8 MiB."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise exc.reason from None
        raise
    except http.client.HTTPException as exc:
        raise OSError("no HTTP response") from exc
    with response:
        # One byte over the limit tells a full-size body from an oversized one.
        data = response.read(_MAX_BODY + 1)
        if len(data) > _MAX_BODY:
            raise OSError("response too large")
        return response.status, data


def _reject_constant(name):
    raise ValueError(f"non-JSON constant {name}")


def _finite_float(text):
    # parse_constant only catches the literals NaN/Infinity; "1e999" parses to inf.
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number out of range")
    return value


def _read_json(data):
    return json.loads(data, parse_constant=_reject_constant, parse_float=_finite_float)


def _read_key(env: str) -> str:
    key = os.environ.get(env, "").strip()
    if not key:
        raise ValueError(f"no Anthropic API key: set {env} in the environment")
    # It goes into a header; anything outside printable ASCII would be refused by
    # http.client or split the header.
    if any(not "!" <= ch <= "~" for ch in key):
        raise ValueError(f"{env} contains whitespace or non-ASCII characters")
    return key


class MessagesClient:
    """One API key and price table, reused across calls. Building it raises ValueError
    when the key is missing or `prices` is malformed; `call` itself never raises."""

    def __init__(self, *, key_env: str = "ANTHROPIC_API_KEY", prices: dict | None = None,
                 timeout: float = 60.0, url: str = MESSAGES_URL,
                 api_version: str = API_VERSION, transport=post_json,
                 clock=time.monotonic):
        self.key_env = key_env
        self._key = _read_key(key_env)
        if prices is not None:
            # A single entry or a whole table; either way a typo fails here, before a
            # call is priced with it.
            single = pricing.price_for(prices, "") is prices
            errors = pricing.validate_price(prices) if single \
                else pricing.validate_table(prices)
            if errors:
                raise ValueError("prices: " + "; ".join(errors))
        self.prices = prices
        self.timeout = timeout
        self.url = url
        self.api_version = api_version
        self._transport = transport
        self._clock = clock

    def __repr__(self):
        return f"MessagesClient(key_env={self.key_env!r}, url={self.url!r})"

    def call(self, model: str, system: str | None, user: str, schema=None, *,
             effort: str | None = "low", max_tokens: int = 2000,
             timeout: float | None = None) -> dict:
        """Send one request and return the result dict described in the module
        docstring. With `schema` None the reply is plain text and `value` is that
        text. `effort` goes in `output_config.effort`; None leaves it out."""
        result = {"status": "failed", "value": None, "reason": None, "usage": {},
                  "cost_usd": None, "seconds": None}
        if schema is not None:
            problems = check_schema(schema)
            if problems:
                result["reason"] = "schema refused before sending: " + "; ".join(problems)
                return result

        request = {"model": model, "max_tokens": max_tokens,
                   "messages": [{"role": "user", "content": user}]}
        if system:
            request["system"] = system
        output_config = {}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        if effort is not None:
            output_config["effort"] = effort
        if output_config:
            request["output_config"] = output_config
        headers = {"x-api-key": self._key, "anthropic-version": self.api_version,
                   "content-type": "application/json"}
        body = json.dumps(request, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")

        started = self._clock()
        try:
            status, response = self._transport(
                self.url, headers, body, self.timeout if timeout is None else timeout)
        except Exception as exc:     # the contract is a result, never a raise
            result["reason"] = f"transport error: {type(exc).__name__}"
        else:
            if status == 200:
                result["status"] = "unscored"
                result["reason"] = "unreadable Messages reply"
                self._score(response, schema, result)
            else:
                result["reason"] = f"HTTP {status}"
        result["seconds"] = self._clock() - started

        price = pricing.price_for(self.prices, model) if self.prices is not None else None
        if price is not None and result["usage"]:
            result["cost_usd"] = pricing.cost(result["usage"], price)
        if result["reason"] is not None:
            result["reason"] = result["reason"].replace(self._key, "[key]")
        return result

    @staticmethod
    def _score(response, schema, result):
        try:
            reply = _read_json(response)
        except (ValueError, TypeError, RecursionError):
            return
        if not isinstance(reply, dict):
            return
        usage = reply.get("usage")
        if isinstance(usage, dict):
            result["usage"] = usage
        stop = reply.get("stop_reason")
        if stop != "end_turn":
            result["reason"] = f"reply stopped with {str(stop)[:40]!r}, not end_turn"
            return
        content = reply.get("content")
        if not isinstance(content, list):
            return
        text = "".join(block["text"] for block in content
                       if isinstance(block, dict) and block.get("type") == "text"
                       and isinstance(block.get("text"), str))
        if schema is None:
            value = text
        else:
            try:
                value = _read_json(text)
            except (ValueError, RecursionError):
                result["reason"] = "reply text is not JSON"
                return
            so = structured_output()
            errors = so.validate(value, schema)
            if errors:
                result["reason"] = ("reply does not match the schema: "
                                    + "; ".join(f"{e['path']}: {e['message']}" for e in errors[:3]))
                return
        result.update(status="ok", value=value, reason=None)

    def runner(self, model: str, system: str | None = None, *, schema=None,
               effort: str | None = "low", max_tokens: int = 2000,
               on_result=None) -> Runner:
        """A `runner(prompt, *, label="") -> str` for code written against
        `runners.claude_cli`. The prompt is the user message. With a schema the reply
        is the validated value re-serialized as JSON, so `structured_output.extract_json` and
        `json.loads` both read it. Anything but "ok" raises RunnerError naming the
        label and the reason. `on_result(label, result)` sees every result dict, ok or
        not, for cost and failure logging."""
        def run(prompt: str, *, label: str = "") -> str:
            result = self.call(model, system, prompt, schema, effort=effort,
                               max_tokens=max_tokens)
            if on_result is not None:
                on_result(label, result)
            if result["status"] != "ok":
                raise RunnerError(f"{label}: {result['status']}: {result['reason']}")
            if schema is None:
                return result["value"]
            return json.dumps(result["value"], ensure_ascii=False)
        return run
