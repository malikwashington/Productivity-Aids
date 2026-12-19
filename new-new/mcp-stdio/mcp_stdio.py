#!/usr/bin/env python3
"""mcp_stdio.py - a Model Context Protocol server with no SDK: JSON-RPC 2.0 over stdio, stdlib only.

Answers "can I give an agent a governed set of tools without installing an SDK I cannot vouch for?":
every line of the protocol is here, tools are declared in a JSON file (or registered from Python with a
decorator), arguments are validated before anything runs, write tools are off unless the config opts
in, and every call lands in an audit JSONL.

Protocol (pinned): protocolVersion "2025-06-18" (preferred) and "2025-03-26". A client asking for any
other version is answered with "2025-06-18"; the client decides whether to continue.
Methods: initialize, notifications/initialized, ping, tools/list, tools/call, resources/list,
resources/read, prompts/list, prompts/get. Messages are newline-delimited JSON on stdin/stdout;
all logging goes to stderr (stdout carries protocol messages only).

Tool kinds (tools.example.json):
    command   argv template, {arg} placeholders filled from validated arguments, never a shell.
              Built-ins: ${python} (this interpreter), ${config_dir}.
    sql       read-only SQL file (single SELECT/WITH statement) run against sqlite (opened mode=ro,
              query_only) or any DB-API module; named parameters (:name) bound from arguments.
    http_get  GET to base_url + path template; base_url must sit under an http_allowlist entry;
              redirects are refused; header values come from env var NAMES.
    python    handlers registered with @server.tool() in a --handlers file exposing register(server).

Usage:
    python mcp_stdio.py serve --config mcp-stdio.json [--handlers example/handlers.py ...]
    python mcp_stdio.py check --config mcp-stdio.json [--handlers ...]       # validate config, list tools
    python mcp_stdio.py call  --config mcp-stdio.json --tool NAME --args '{"k": "v"}'   # one-shot debug

Inputs:
    --config     server config (copy mcp-stdio.example.json): server name, tools_file, audit_log,
                 allow_write_tools, http_allowlist, resources, prompts. Paths are relative to the config.
    --handlers   Python file(s) defining register(server); repeatable.

Outputs:
    stdout       JSON-RPC responses only (serve) / a tool listing (check) / the tool result (call)
    audit_log    one JSON line per tools/call: ts, tool, kind, arg keys, args_sha256, outcome, duration_ms
    stderr       logs

Exit codes: 0 clean (serve: stdin closed), 1 tool returned isError (call), 2 bad config or input.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import importlib
import importlib.util
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

SERVER_VERSION = "0.1.0"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26")
LATEST_VERSION = SUPPORTED_VERSIONS[0]

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (
    -32700, -32600, -32601, -32602, -32603)

LOG = logging.getLogger("mcp-stdio")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
SQL_MUTATION = re.compile(
    r"(?is)\b(insert|update|delete|drop|alter|truncate|create|merge|grant|revoke|attach|"
    r"detach|pragma|vacuum|reindex|exec|execute|copy|upsert)\b")
SQL_PARAM = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
DEFAULT_MAX_OUTPUT = 65536


class ConfigError(Exception):
    """Bad config or tool definition: exit 2."""


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


class ToolError(Exception):
    """A tool ran and failed: reported as a result with isError true, not a protocol error."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---------------------------------------------------------------- tiny JSON-schema subset
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
          "array": list, "object": dict, "null": type(None)}


def validate_schema(value: Any, schema: dict, path: str = "arguments") -> List[str]:
    """Validate against a minimal JSON-schema subset: type, properties, required,
    additionalProperties (bool), enum, minLength/maxLength, minimum/maximum, pattern, items."""
    errs: List[str] = []
    t = schema.get("type")
    if t:
        types = t if isinstance(t, list) else [t]
        ok = False
        for name in types:
            py = _TYPES.get(name)
            if py is None:
                continue
            if name in ("integer", "number") and isinstance(value, bool):
                continue
            if isinstance(value, py):
                ok = True
        if not ok:
            return [f"{path}: expected {t}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: does not match pattern {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            errs.extend(validate_schema(item, schema["items"], f"{path}[{i}]"))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required '{req}'")
        for k, v in value.items():
            if k in props:
                errs.extend(validate_schema(v, props[k], f"{path}.{k}"))
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected property '{k}'")
    return errs


def fill(template: str, args: Dict[str, Any], builtins: Dict[str, str], quote: bool = False) -> str:
    """Strict {name} substitution: an unknown placeholder is a ToolError, never left in place."""
    for k, v in builtins.items():
        template = template.replace("${" + k + "}", v)

    def rep(m: "re.Match[str]") -> str:
        key = m.group(1)
        if key not in args:
            raise ToolError(f"template needs argument '{key}' which was not supplied")
        val = args[key]
        if isinstance(val, (dict, list)):
            raise ToolError(f"argument '{key}' must be a scalar to fill a template")
        s = ("true" if val else "false") if isinstance(val, bool) else str(val)
        return urllib.parse.quote(s, safe="") if quote else s
    return PLACEHOLDER.sub(rep, template)


# ---------------------------------------------------------------- tools
class Tool:
    def __init__(self, name: str, description: str, input_schema: dict, kind: str,
                 annotations: Optional[dict] = None, spec: Optional[dict] = None,
                 handler: Optional[Callable[..., Any]] = None):
        if not re.match(r"^[A-Za-z0-9_\-.]{1,128}$", name or ""):
            raise ConfigError(f"invalid tool name {name!r}")
        self.name, self.description, self.kind = name, description or "", kind
        self.input_schema = input_schema or {"type": "object", "properties": {}}
        ann = {"readOnlyHint": True}
        ann.update(annotations or {})
        self.annotations = ann
        self.spec, self.handler = spec or {}, handler

    @property
    def read_only(self) -> bool:
        return bool(self.annotations.get("readOnlyHint", True))

    def describe(self) -> dict:
        return {"name": self.name, "description": self.description,
                "inputSchema": self.input_schema, "annotations": self.annotations}


def _text(obj: Any) -> str:
    return obj if isinstance(obj, str) else json.dumps(obj, indent=2, default=str, sort_keys=True)


def check_read_only_sql(sql: str) -> str:
    body = re.sub(r"--[^\n]*", " ", sql)
    body = re.sub(r"/\*.*?\*/", " ", body, flags=re.S).strip().rstrip(";").strip()
    if ";" in body:
        raise ConfigError("sql tool: exactly one statement allowed")
    if not re.match(r"(?is)^(select|with)\b", body):
        raise ConfigError("sql tool: statement must start with SELECT or WITH")
    # strip string literals before the keyword check so 'update' inside a value is not a mutation
    if SQL_MUTATION.search(re.sub(r"'(?:[^']|'')*'", "''", body)):
        raise ConfigError("sql tool: statement contains a mutating keyword")
    return body


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise ToolError(f"redirect to {newurl} refused (redirects are never followed)")


def url_allowed(url: str, allowlist: List[str]) -> bool:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or ".." in u.path.split("/"):
        return False
    for entry in allowlist:
        a = urllib.parse.urlsplit(entry)
        if (u.scheme, u.netloc.lower()) == (a.scheme, a.netloc.lower()):
            prefix = a.path if a.path.endswith("/") else a.path + "/"
            if (u.path + "/").startswith(prefix) or u.path == a.path:
                return True
    return False


# ---------------------------------------------------------------- server
class Session:
    def __init__(self) -> None:
        self.initialized = False
        self.protocol_version: Optional[str] = None
        self.client_info: dict = {}


class Server:
    def __init__(self, name: str = "mcp-stdio", version: str = SERVER_VERSION,
                 config: Optional[dict] = None, base_dir: Optional[Path] = None):
        self.config = config or {}
        self.name, self.version = name, version
        self.base_dir = Path(base_dir or ".").resolve()
        self.allow_write = bool(self.config.get("allow_write_tools", False))
        self.allowlist: List[str] = list(self.config.get("http_allowlist", []))
        self.instructions = self.config.get("instructions")
        self.tools: Dict[str, Tool] = {}
        self.resources: Dict[str, dict] = {}
        self.resource_handlers: Dict[str, Callable[[], str]] = {}
        self.prompts: Dict[str, dict] = {}
        audit = self.config.get("audit_log")
        self.audit_path = (self.base_dir / audit) if audit else None
        self.audit_include_args = bool(self.config.get("audit_include_args", False))

    # ---- registration
    def tool(self, name: Optional[str] = None, description: Optional[str] = None,
             input_schema: Optional[dict] = None, read_only: bool = True,
             annotations: Optional[dict] = None) -> Callable:
        """Decorator: register fn(**arguments) -> str | dict | list | [content items]."""
        def deco(fn: Callable) -> Callable:
            ann = dict(annotations or {})
            ann["readOnlyHint"] = read_only
            self.add_tool(Tool(name or fn.__name__, description or (fn.__doc__ or "").strip(),
                               input_schema or {"type": "object", "properties": {}},
                               "python", ann, handler=fn))
            return fn
        return deco

    def add_tool(self, tool: Tool) -> None:
        if tool.name in self.tools:
            raise ConfigError(f"duplicate tool {tool.name}")
        if not tool.read_only and not self.allow_write:
            LOG.warning("tool %s is a write tool and allow_write_tools is false: not exposed", tool.name)
            return
        self.tools[tool.name] = tool

    def resource(self, uri: str, name: str, mime_type: str = "text/plain", description: str = "") -> Callable:
        def deco(fn: Callable[[], str]) -> Callable:
            self.resources[uri] = {"uri": uri, "name": name, "mimeType": mime_type, "description": description}
            self.resource_handlers[uri] = fn
            return fn
        return deco

    def load_tools_file(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError(f"tools file {path}: {e}")
        base = path.parent.resolve()
        for spec in data.get("tools", []):
            kind = spec.get("kind")
            if kind not in ("command", "sql", "http_get"):
                raise ConfigError(f"tool {spec.get('name')}: kind must be command|sql|http_get")
            spec = dict(spec)
            spec["_base"] = str(base)
            if kind == "command" and not (isinstance(spec.get("argv"), list) and spec["argv"]):
                raise ConfigError(f"tool {spec.get('name')}: command needs a non-empty argv list")
            if kind == "sql":
                f = base / spec.get("sql_file", "")
                if not f.is_file():
                    raise ConfigError(f"tool {spec.get('name')}: sql_file {f} not found")
                spec["_sql"] = check_read_only_sql(f.read_text(encoding="utf-8"))
                if not (spec.get("sqlite") or spec.get("dbapi")):
                    raise ConfigError(f"tool {spec.get('name')}: sql needs 'sqlite' or 'dbapi'")
            if kind == "http_get":
                if not url_allowed(spec.get("base_url", ""), self.allowlist):
                    raise ConfigError(f"tool {spec.get('name')}: base_url not under http_allowlist")
            self.add_tool(Tool(spec.get("name", ""), spec.get("description", ""), spec.get("inputSchema"),
                               kind, spec.get("annotations"), spec=spec))

    def load_config_extras(self) -> None:
        for r in self.config.get("resources", []):
            p = (self.base_dir / r["path"]).resolve()
            if not p.is_file():
                raise ConfigError(f"resource {r.get('uri')}: {p} not found")
            self.resources[r["uri"]] = {"uri": r["uri"], "name": r.get("name", r["uri"]),
                                        "mimeType": r.get("mimeType", "text/plain"),
                                        "description": r.get("description", "")}
            self.resource_handlers[r["uri"]] = (lambda p=p: p.read_text(encoding="utf-8"))
        for pr in self.config.get("prompts", []):
            if "name" not in pr or "template" not in pr:
                raise ConfigError("each prompt needs name and template")
            self.prompts[pr["name"]] = pr

    # ---- execution
    def run_tool(self, tool: Tool, args: Dict[str, Any]) -> List[dict]:
        builtins = {"python": sys.executable, "config_dir": str(self.base_dir)}
        if tool.kind == "python":
            with contextlib.redirect_stdout(sys.stderr):  # a stray print must not corrupt the protocol
                out = tool.handler(**args)  # type: ignore[misc]
            if isinstance(out, list) and out and all(isinstance(c, dict) and "type" in c for c in out):
                return out
            return [{"type": "text", "text": _text(out)}]
        spec = tool.spec
        cap = int(spec.get("max_output_bytes", DEFAULT_MAX_OUTPUT))
        if tool.kind == "command":
            argv = [fill(a, args, builtins) for a in spec["argv"]]
            cwd = str(Path(spec["_base"]) / spec.get("cwd", "."))
            try:
                proc = subprocess.run(argv, capture_output=True, cwd=cwd, timeout=float(spec.get("timeout", 30)),
                                      stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                raise ToolError(f"command timed out after {spec.get('timeout', 30)}s")
            except OSError as e:
                raise ToolError(f"command failed to start: {e}")
            out = proc.stdout[:cap].decode("utf-8", "replace")
            if proc.returncode != 0:
                err = proc.stderr[-2000:].decode("utf-8", "replace")
                raise ToolError(f"exit {proc.returncode}\n{out}\n{err}".strip())
            return [{"type": "text", "text": out}]
        if tool.kind == "sql":
            return [{"type": "text", "text": _text(self._run_sql(spec, args))}]
        if tool.kind == "http_get":
            return [{"type": "text", "text": self._http_get(spec, args, cap)}]
        raise ToolError(f"unknown tool kind {tool.kind}")

    def _run_sql(self, spec: dict, args: Dict[str, Any]) -> dict:
        sql = spec["_sql"]
        params = {n: args.get(n) for n in SQL_PARAM.findall(sql)}
        max_rows = int(spec.get("max_rows", 1000))
        if spec.get("sqlite"):
            db = (Path(spec["_base"]) / spec["sqlite"]).resolve()
            if not db.is_file():
                raise ToolError(f"database not found: {db.name}")
            conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            conn.execute("PRAGMA query_only = ON")
        else:
            d = spec["dbapi"]
            mod = importlib.import_module(d["module"])
            kwargs = dict(d.get("connect", {}))
            for key, env in d.get("secret_env", {}).items():
                if env not in os.environ:
                    raise ToolError(f"env var {env} for connect '{key}' is not set")
                kwargs[key] = os.environ[env]
            conn = mod.connect(**kwargs)
            if d.get("paramstyle", "named") == "pyformat":
                sql = SQL_PARAM.sub(lambda m: "%(" + m.group(1) + ")s", sql)
        try:
            cur = conn.cursor()
            cur.execute(sql, params)
            cols = [c[0] for c in (cur.description or [])]
            rows = cur.fetchmany(max_rows + 1)
            truncated = len(rows) > max_rows
            rows = [list(r) for r in rows[:max_rows]]
        except Exception as e:  # driver errors vary by module
            raise ToolError(f"query failed: {e}")
        finally:
            with contextlib.suppress(Exception):
                conn.rollback()
            conn.close()
        return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}

    def _http_get(self, spec: dict, args: Dict[str, Any], cap: int) -> str:
        url = spec["base_url"].rstrip("/") + "/" + fill(spec.get("path", ""), args, {}, quote=True).lstrip("/")
        q = {k: args[k] for k in spec.get("query", []) if k in args}
        if q:
            url += "?" + urllib.parse.urlencode(q)
        if not url_allowed(url, self.allowlist):
            raise ToolError("resolved URL is outside the http_allowlist")
        req = urllib.request.Request(url, method="GET", headers={"Accept": spec.get("accept", "application/json")})
        for h, env in spec.get("headers_env", {}).items():
            if env not in os.environ:
                raise ToolError(f"env var {env} for header {h} is not set")
            req.add_header(h, os.environ[env])
        handlers: list = [NoRedirect()]
        if not self.config.get("use_env_proxy", False):
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(req, timeout=float(spec.get("timeout", 15))) as resp:
                return resp.read(cap).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise ToolError(f"HTTP {e.code}")
        except urllib.error.URLError as e:
            raise ToolError(f"request failed: {e.reason}")

    def audit(self, event: dict) -> None:
        if not self.audit_path:
            return
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True, default=str) + "\n")

    def call_tool(self, name: str, args: Any) -> dict:
        tool = self.tools.get(name)
        args = {} if args is None else args
        event = {"ts": now(), "tool": name, "kind": tool.kind if tool else None,
                 "arg_keys": sorted(args) if isinstance(args, dict) else None,
                 "args_sha256": hashlib.sha256(json.dumps(args, sort_keys=True, default=str)
                                               .encode()).hexdigest()}
        if self.audit_include_args:
            event["args"] = args
        t0 = time.monotonic()
        try:
            if tool is None:
                raise RpcError(INVALID_PARAMS, f"unknown tool: {name}")
            if not isinstance(args, dict):
                raise RpcError(INVALID_PARAMS, "arguments must be an object")
            errs = validate_schema(args, tool.input_schema)
            if errs:
                raise RpcError(INVALID_PARAMS, "invalid arguments", {"errors": errs})
            try:
                content, is_error = self.run_tool(tool, args), False
            except ToolError as e:
                content, is_error = [{"type": "text", "text": str(e)}], True
            except Exception as e:  # a handler bug is the tool's failure, reported to the model
                LOG.exception("tool %s raised", name)
                content, is_error = [{"type": "text", "text": f"tool raised {type(e).__name__}: {e}"}], True
            event["outcome"] = "error" if is_error else "ok"
            return {"content": content, "isError": is_error}
        except RpcError as e:
            event["outcome"] = "rejected"
            event["reason"] = e.message
            raise
        finally:
            event["duration_ms"] = round((time.monotonic() - t0) * 1000, 1)
            self.audit(event)

    # ---- protocol
    def handle(self, msg: Any, session: Session) -> Optional[dict]:
        """Handle one decoded JSON-RPC message; return the response, or None for a notification."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            rid = msg.get("id") if isinstance(msg, dict) else None
            if isinstance(msg, dict) and "method" not in msg and ("result" in msg or "error" in msg):
                return None  # a response to a request we never send; ignore
            return _error(rid, INVALID_REQUEST, "invalid JSON-RPC 2.0 request")
        is_note = "id" not in msg
        rid = msg.get("id")
        if not is_note and not (rid is None or isinstance(rid, (str, int))) or isinstance(rid, bool):
            return _error(None, INVALID_REQUEST, "id must be a string or integer")
        method, params = msg["method"], msg.get("params") or {}
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = self.dispatch(method, params, session, is_note)
        except RpcError as e:
            return None if is_note else _error(rid, e.code, e.message, e.data)
        except Exception as e:
            LOG.exception("internal error on %s", method)
            return None if is_note else _error(rid, INTERNAL_ERROR, f"internal error: {type(e).__name__}")
        if is_note:
            return None
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def dispatch(self, method: str, params: dict, session: Session, is_note: bool) -> Any:
        if method == "initialize":
            asked = params.get("protocolVersion")
            ver = asked if asked in SUPPORTED_VERSIONS else LATEST_VERSION
            session.protocol_version, session.client_info = ver, params.get("clientInfo") or {}
            LOG.info("initialize: client asked %s, using %s", asked, ver)
            res = {"protocolVersion": ver,
                   "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False},
                                    "prompts": {"listChanged": False}, "logging": {}},
                   "serverInfo": {"name": self.name, "version": self.version}}
            if self.instructions:
                res["instructions"] = self.instructions
            return res
        if method == "notifications/initialized":
            session.initialized = True
            return None
        if method == "ping":
            return {}
        if method.startswith("notifications/"):
            return None  # cancelled, progress, ...: accepted and ignored
        if session.protocol_version is None:
            raise RpcError(INVALID_REQUEST, "server not initialized: send initialize first")
        if method == "tools/list":
            return {"tools": [t.describe() for t in self.tools.values()]}
        if method == "tools/call":
            if not isinstance(params.get("name"), str):
                raise RpcError(INVALID_PARAMS, "tools/call needs a string 'name'")
            return self.call_tool(params["name"], params.get("arguments"))
        if method == "resources/list":
            return {"resources": list(self.resources.values())}
        if method == "resources/read":
            uri = params.get("uri")
            if uri not in self.resource_handlers:
                raise RpcError(INVALID_PARAMS, f"unknown resource: {uri}")
            text = self.resource_handlers[uri]()
            return {"contents": [{"uri": uri, "mimeType": self.resources[uri]["mimeType"], "text": text}]}
        if method == "prompts/list":
            return {"prompts": [{"name": p["name"], "description": p.get("description", ""),
                                 "arguments": p.get("arguments", [])} for p in self.prompts.values()]}
        if method == "prompts/get":
            p = self.prompts.get(params.get("name"))
            if p is None:
                raise RpcError(INVALID_PARAMS, f"unknown prompt: {params.get('name')}")
            given = params.get("arguments") or {}
            vals = {}
            for a in p.get("arguments", []):
                if a.get("required") and a["name"] not in given:
                    raise RpcError(INVALID_PARAMS, f"prompt argument '{a['name']}' is required")
                vals[a["name"]] = str(given.get(a["name"], ""))
            try:
                text = fill(p["template"], vals, {})
            except ToolError as e:
                raise RpcError(INVALID_PARAMS, str(e))
            return {"description": p.get("description", ""),
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
        if method == "logging/setLevel":
            return {}
        raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")

    def handle_line(self, line: str, session: Session) -> Optional[dict]:
        try:
            msg = json.loads(line)
        except ValueError:
            return _error(None, PARSE_ERROR, "parse error")
        if isinstance(msg, list):
            return _error(None, INVALID_REQUEST, "JSON-RPC batches are not supported")
        return self.handle(msg, session)

    def serve_stdio(self, stdin=None, stdout=None) -> int:
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer
        session = Session()
        LOG.info("serving %s on stdio (%d tools)", self.name, len(self.tools))
        for raw in stdin:
            line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
            if not line:
                continue
            resp = self.handle_line(line, session)
            if resp is not None:
                data = (json.dumps(resp, separators=(",", ":"), default=str) + "\n").encode("utf-8")
                stdout.write(data)
                stdout.flush()
        LOG.info("stdin closed; exiting")
        return 0


def _error(rid: Any, code: int, message: str, data: Any = None) -> dict:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": err}


def build_server(config_path: Optional[str], handlers: List[str]) -> Server:
    cfg: dict = {}
    base = Path(".")
    if config_path:
        p = Path(config_path)
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError(f"config {config_path}: {e}")
        base = p.parent
    srv_info = cfg.get("server", {})
    server = Server(srv_info.get("name", "mcp-stdio"), srv_info.get("version", SERVER_VERSION), cfg, base)
    if cfg.get("tools_file"):
        server.load_tools_file((server.base_dir / cfg["tools_file"]))
    server.load_config_extras()
    for h in handlers:
        hp = Path(h).resolve()
        spec = importlib.util.spec_from_file_location(f"mcp_handlers_{hp.stem}", hp)
        if spec is None or spec.loader is None or not hp.is_file():
            raise ConfigError(f"handlers file {h} not found")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        if not hasattr(mod, "register"):
            raise ConfigError(f"handlers file {h} has no register(server)")
        mod.register(server)
    return server


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="MCP server over stdio, no SDK.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "check", "call"):
        s = sub.add_parser(name)
        s.add_argument("--config")
        s.add_argument("--handlers", action="append", default=[])
        s.add_argument("--log-level", default="INFO")
        if name == "call":
            s.add_argument("--tool", required=True)
            s.add_argument("--args", default="{}")
    a = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=getattr(logging, a.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        server = build_server(a.config, a.handlers)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    if a.cmd == "serve":
        return server.serve_stdio()
    if a.cmd == "check":
        for t in server.tools.values():
            print(f"{t.name:<28} {t.kind:<9} {'read-only' if t.read_only else 'WRITE':<9} {t.description}")
        for r in server.resources.values():
            print(f"resource {r['uri']}")
        for p in server.prompts.values():
            print(f"prompt   {p['name']}")
        return 0
    try:
        args = json.loads(a.args)
        res = server.call_tool(a.tool, args)
    except ValueError as e:
        print(f"bad --args: {e}", file=sys.stderr)
        return 2
    except RpcError as e:
        print(f"rejected ({e.code}): {e.message} {e.data or ''}", file=sys.stderr)
        return 2
    for c in res["content"]:
        print(c.get("text", json.dumps(c)))
    return 1 if res["isError"] else 0


if __name__ == "__main__":
    sys.exit(main())
