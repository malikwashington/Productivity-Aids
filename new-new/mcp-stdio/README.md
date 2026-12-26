# mcp-stdio

A Model Context Protocol server with no SDK: JSON-RPC 2.0 over stdio, tools declared in JSON or
registered from Python, every call validated and audited. Plus `mcp_probe.py`, a contract test for any
stdio MCP server.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"can I give an agent a governed set of tools when no SDK is on the approved list?"*

An MCP SDK is a dependency tree someone has to approve, pin and patch. The protocol itself is small:
newline-delimited JSON-RPC over stdin/stdout. This implements it in one stdlib file you can read
end to end, and puts the controls where a reviewer expects them:

- **Arguments are validated** against each tool's `inputSchema` before anything runs
  (`additionalProperties: false` stops a model inventing a `shell` argument).
- **Read-only by default.** `annotations.readOnlyHint` defaults to `true`. A tool that declares
  `readOnlyHint: false` is not even listed unless the config sets `allow_write_tools: true`.
- **No shell.** Command tools are argv templates; an argument fills one argv slot, never a command line.
- **SQL tools are read-only twice:** the file must be one `SELECT`/`WITH` statement with no mutating
  keyword (checked at load), and sqlite is opened `mode=ro` with `PRAGMA query_only`. Arguments are
  bound parameters, never string-built.
- **HTTP tools are allowlisted.** `base_url` must sit under an `http_allowlist` entry, path arguments
  are URL-quoted, `..` is refused, redirects are never followed, env proxies are ignored unless
  `use_env_proxy: true`, and header values come from env var **names**.
- **Every `tools/call` is audited** to JSONL: tool, kind, argument keys, an argument hash (values only
  with `audit_include_args: true`), outcome, duration. Rejected calls are audited too.

## Usage

```bash
python example/make_demo_db.py                                  # synthetic sqlite for the sql tools
python mcp_stdio.py check --config mcp-stdio.example.json --handlers example/handlers.py
python mcp_stdio.py call  --config mcp-stdio.example.json --tool echo_text --args '{"text": "hi"}'
python mcp_stdio.py serve --config mcp-stdio.example.json --handlers example/handlers.py

# contract test (CI): exit 1 on any mismatch
python mcp_probe.py --calls calls.example.jsonl --expect-tools echo_text,find_items --junit probe.xml \
  -- python mcp_stdio.py serve --config mcp-stdio.example.json --handlers example/handlers.py

# Streamable HTTP transport (POST JSON-RPC), loopback only by default
python http/mcp_http.py --config mcp-stdio.example.json --handlers example/handlers.py --port 8770
```

| Command | Does |
|---|---|
| `serve` | speaks MCP on stdin/stdout until stdin closes |
| `check` | loads config + handlers, lists tools (kind, read-only/WRITE), resources and prompts; exit 2 on a bad config |
| `call` | runs one tool locally through the same validation and audit path; exit 1 if `isError` |

### Inputs

| Input | Meaning |
|---|---|
| `--config` | copy `mcp-stdio.example.json`: `server`, `instructions`, `tools_file`, `audit_log`, `audit_include_args`, `allow_write_tools`, `use_env_proxy`, `http_allowlist`, `resources[]` (uri, path, mimeType), `prompts[]` (name, arguments, `{arg}` template). Paths are relative to the config. |
| `tools_file` | copy `tools.example.json`. Each tool: `name`, `description`, `inputSchema`, optional `annotations`, and a `kind`: |
| &nbsp;&nbsp;`command` | `argv` list, `{arg}` placeholders, built-ins `${python}` and `${config_dir}`; `timeout`, `cwd`, `max_output_bytes`. Non-zero exit = `isError`. |
| &nbsp;&nbsp;`sql` | `sql_file` plus `sqlite` (path) or `dbapi` `{module, connect{}, secret_env{kwarg: ENV_NAME}, paramstyle: named\|pyformat}`; `:name` params bound from arguments; `max_rows`. |
| &nbsp;&nbsp;`http_get` | `base_url`, `path` template, `query` (argument names sent as query string), `headers_env {Header: ENV_NAME}`, `timeout`. |
| `--handlers` | Python file with `register(server)`; use `@server.tool(description=, input_schema=, read_only=)` and `@server.resource(uri, name, mime_type)`. See `example/handlers.py`. |
| `--calls` (probe) | JSONL cases: `{"id", "tool", "arguments", "expect": {isError, contains[], not_contains[], equals, error_code}}` or `{"id", "method", "params", "expect"}`. See `calls.example.jsonl`. |

Arguments are checked by the `structured-output` module (`depends_on`), found by registry name, so the
supported keywords are its list. A required argument that is `None`, `""`, `[]` or `{}` counts as missing unless
its schema explicitly accepts it (`minLength: 0`, `minItems: 0`, `minProperties: 0`, an `enum`/`const` holding the
value, or `null` in `type`); a bare `"type": "string"` does not accept `""`. The old local checker let an empty
required argument through. Errors read `<json-pointer>: <message>`. Keywords it does not enforce are passed to the
client unchecked.

## Output

- **Protocol** — pinned `protocolVersion`s: **`2025-06-18`** (preferred) and **`2025-03-26`**. A
  client asking for either gets it echoed; any other request is answered with `2025-06-18`.
  Methods: `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`
  (`{content: [{type: "text", text}], isError}`), `resources/list`, `resources/read`, `prompts/list`,
  `prompts/get`, plus `logging/setLevel` (accepted, no-op). Requests before `initialize` are refused.
- **Errors** — `-32700` parse error, `-32600` invalid request (also batches, and calls before
  initialize), `-32601` unknown method, `-32602` unknown tool / prompt / resource or arguments that fail
  the schema (`data.errors` lists why), `-32603` internal error. A tool that ran and failed is a
  *result* with `isError: true`, so the model can see and react to it.
- **stderr** — all logs. A handler's stray `print()` is redirected to stderr so it can never corrupt
  the protocol stream.
- **audit JSONL** — one line per call, e.g.
  `{"tool": "find_items", "kind": "sql", "arg_keys": ["term"], "args_sha256": "...", "outcome": "ok", "duration_ms": 1.9}`
- **probe** — `PASS`/`FAIL` per check, `n/m checks passed`, optional JUnit XML. Exit 0 / 1 / 2.

Client wiring: `claude-code/.mcp.json` (project-scoped fragment) and
`claude-desktop/claude_desktop_config.snippet.json`. Replace the `<placeholders>` with absolute paths.

## Notes

- **HTTP transport is partial.** `http/mcp_http.py` implements the Streamable HTTP POST path:
  JSON responses, `202` for notifications, `Mcp-Session-Id` issued on initialize and required after,
  `MCP-Protocol-Version` header checked, `DELETE` ends a session, `Origin` checked against an allowlist
  (DNS-rebinding guard), optional bearer token from an env var name, body size cap, binds 127.0.0.1.
  **Not implemented:** SSE streaming (`GET` returns 405; POST never answers with `text/event-stream`),
  resumability, server-to-client requests. Put TLS and real auth in front of it before leaving loopback.
- Batches are refused: `2025-06-18` removed JSON-RPC batching, and one behaviour for both versions is
  simpler to vouch for.
- No pagination: `tools/list` returns every tool. Fine for tens of tools; split servers beyond that.
- `dbapi` SQL tools rely on the statement check plus **your connecting role being read-only**; the
  driver cannot be forced into read-only mode generically. Grant the role `SELECT` only.
- Write tools exist for a reason (e.g. drafting a file); keep them in a separate config with
  `allow_write_tools: true` so read-only and write servers are reviewed and approved separately.
- `mcp_probe.py` knows nothing about this server; point it at any stdio MCP server to pin its contract.
