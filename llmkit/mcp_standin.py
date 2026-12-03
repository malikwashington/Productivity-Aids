"""A scripted stand-in for a model that uses a remote MCP server, for end-to-end tests.

Testing the code around an agent (the tool server, the budget, the grounded-answer
check) normally needs a model in the loop, which is slow, costs money and does not
repeat. `ScriptedProvider` plays a fixed script instead: it lists the tools on a real
MCP server over streamable HTTP, makes the scripted calls, and returns a reply shaped
like an OpenAI Responses API result (`mcp_list_tools`, `mcp_call`, `message` items).
So `grounded.responses_mcp_payloads` and `grounded.served` consume it exactly as they
would a real response.

A script is

    {"calls": [{"tool": "search", "arguments": {"query": "..."}}],
     "reply": {... any JSON, typically a grounded reply ...}}

Handles are minted by the server at call time, so the script cannot know them. Any
string in the reply that is exactly `$handle:<call>:<item>` is replaced with the
handle field of item <item> in the JSON output of call <call> (both from 0), which
keeps the script honest: it can only cite what the server really returned.

The `mcp` package (Python 3.10+) is optional and imported only when a call is made;
`substitute_handles` and `ToolServerRefused` need nothing beyond the stdlib.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid

from .grounded import canonical

__all__ = ["ToolServerRefused", "HANDLE_REF", "substitute_handles", "run_calls",
           "ScriptedProvider"]

HANDLE_REF = re.compile(r"\$handle:(-?[0-9]+):(-?[0-9]+)")


class ToolServerRefused(Exception):
    """The tool server answered 401 or 403. `reason` is the body's "error" field when
    it has one (a budget server's refusal reason, say), else "http_401"/"http_403"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def substitute_handles(value, calls: list, *, field: str = "handle",
                       items_key: str = "evidence"):
    """`value` with every `$handle:<call>:<item>` string replaced by
    `json.loads(calls[call]["output"])[items_key][item][field]`.

    `calls` are the `mcp_call` items in script order, failed ones included, so indexes
    match the script. Only a whole string is replaced, never a placeholder inside a
    longer string. The defaults match the payload shape `grounded.served` reads. Raises
    ValueError for a reference that does not resolve: a script citing a call that
    failed, or an item the server did not return, is a broken test."""
    if isinstance(value, dict):
        return {key: substitute_handles(item, calls, field=field, items_key=items_key)
                for key, item in value.items()}
    if isinstance(value, list):
        return [substitute_handles(item, calls, field=field, items_key=items_key)
                for item in value]
    if not isinstance(value, str):
        return value
    match = HANDLE_REF.fullmatch(value)
    if match is None:
        return value
    call_index, item_index = map(int, match.groups())
    if call_index < 0 or item_index < 0:
        raise ValueError(f"invalid handle reference {value}: indexes count from 0")
    try:
        payload = json.loads(calls[call_index]["output"])
        return payload[items_key][item_index][field]
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid handle reference {value}: "
                         f"{type(exc).__name__}: {exc}") from exc


def _import_mcp():
    try:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client
    except ImportError as exc:
        raise ImportError("mcp_standin needs the mcp package (Python 3.10+): "
                          "pip install mcp") from exc
    return ClientSession, streamable_http_client, create_mcp_http_client


def _field(obj, snake: str, camel: str):
    # mcp 1.x models use camelCase attributes (inputSchema, isError); 2.x snake_case.
    return getattr(obj, snake, getattr(obj, camel, None))


def _find_refusal(exc):
    """The ToolServerRefused inside `exc`, however deeply anyio's task groups wrapped
    it. Walks `.exceptions` by hand: `except*` would not parse on Python 3.9."""
    stack, seen = [exc], set()
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ToolServerRefused):
            return current
        stack.extend(reversed(getattr(current, "exceptions", None) or ()))
        stack.append(current.__cause__)
        stack.append(current.__context__)
    return None


async def _raise_on_refusal(response):
    if response.status_code not in (401, 403):
        return
    await response.aread()
    reason = f"http_{response.status_code}"
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("error"), str) and body["error"]:
        reason = body["error"]
    raise ToolServerRefused(reason)


def _result_text(result) -> str:
    # A result may carry several content blocks, or none, or only images.
    return "".join(getattr(block, "text", "") or "" for block in result.content or ())


def _result_error(text: str):
    """The error to report for a failed call. A server that returns JSON
    `{"error": ...}` gets that value; any other text (an MCP SDK's "Error executing
    tool ..." message) is kept as `{"message": text}`."""
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict) and "error" in body:
        return body["error"]
    return {"message": text}


async def _run_calls(server_url, calls, headers, server_label):
    ClientSession, streamable_http_client, create_mcp_http_client = _import_mcp()
    async with create_mcp_http_client(headers=headers) as http_client:
        http_client.event_hooks["response"].append(_raise_on_refusal)
        async with streamable_http_client(server_url, http_client=http_client) as streams:
            async with ClientSession(*streams[:2]) as session:
                await session.initialize()
                listing = await session.list_tools()
                output = [{
                    "type": "mcp_list_tools",
                    "id": f"mcpl_{uuid.uuid4().hex}",
                    "server_label": server_label,
                    "tools": [{"name": tool.name, "description": tool.description,
                               "input_schema": _field(tool, "input_schema", "inputSchema")}
                              for tool in listing.tools],
                    "error": None,
                }]
                for call in calls:
                    name, arguments = call["tool"], call.get("arguments") or {}
                    result = await session.call_tool(name, arguments)
                    text = _result_text(result)
                    failed = bool(_field(result, "is_error", "isError"))
                    output.append({
                        "type": "mcp_call",
                        "id": f"mcp_{uuid.uuid4().hex}",
                        "server_label": server_label,
                        "status": "failed" if failed else "completed",
                        "name": name,
                        "arguments": canonical(arguments).decode("utf-8"),
                        "output": None if failed else text,
                        "error": _result_error(text) if failed else None,
                    })
    return output


def run_calls(server_url: str, calls: list, *, headers: dict | None = None,
              server_label: str = "tools") -> list:
    """List the server's tools, then make `calls` (`{"tool", "arguments"}`) in order.
    Returns the Responses-shaped output items. Raises ToolServerRefused on a 401/403,
    unwrapped from the exception group the transport raises it in. Must not be called
    from a running event loop."""
    try:
        return asyncio.run(_run_calls(server_url, calls, headers, server_label))
    except Exception as exc:
        refusal = _find_refusal(exc)
        if refusal is None:
            raise
        raise refusal from None


class ScriptedProvider:
    """`create_response(request)` plays the script against the request's MCP tool.

    The request is Responses-API shaped; its `tools` must include one
    `{"type": "mcp", "server_url": ..., "server_label": ..., "headers": {...}}`
    (headers optional). The script's reply, after handle substitution, is returned as
    the message's output_text, in canonical JSON unless it is already a string.
    `calls` counts create_response calls."""

    def __init__(self, script: dict, *, handle_field: str = "handle",
                 items_key: str = "evidence"):
        self.script = script
        self.handle_field = handle_field
        self.items_key = items_key
        self.calls = 0

    def create_response(self, request: dict) -> dict:
        self.calls += 1
        tool = next((t for t in request.get("tools") or () if t.get("type") == "mcp"), None)
        if tool is None:
            raise ValueError("the request has no tool of type mcp")
        output = run_calls(tool["server_url"], self.script.get("calls") or [],
                           headers=tool.get("headers"),
                           server_label=tool.get("server_label", "tools"))
        made = [item for item in output if item["type"] == "mcp_call"]
        reply = substitute_handles(self.script["reply"], made, field=self.handle_field,
                                   items_key=self.items_key)
        text = reply if isinstance(reply, str) else canonical(reply).decode("utf-8")
        output.append({"type": "message", "id": f"msg_{uuid.uuid4().hex}",
                       "role": "assistant", "status": "completed",
                       "content": [{"type": "output_text", "text": text,
                                    "annotations": []}]})
        return {"object": "response", "status": "completed", "output": output}
