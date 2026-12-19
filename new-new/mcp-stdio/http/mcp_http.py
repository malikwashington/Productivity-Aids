#!/usr/bin/env python3
"""mcp_http.py - minimal MCP Streamable HTTP transport (POST JSON-RPC) over http.server. PARTIAL.

Answers "can the same governed tool server be reached over HTTP on loopback?". It reuses
../mcp_stdio.py (same tools, validation, audit) and implements the POST half of Streamable HTTP:

    POST /mcp   one JSON-RPC message -> application/json response; notification -> 202, no body
    DELETE /mcp ends the session named by Mcp-Session-Id
    GET /mcp    405: SSE streaming is NOT implemented (partial transport)

Sessions: initialize returns an Mcp-Session-Id header; every later request must send it (400 if
missing, 404 if unknown). MCP-Protocol-Version, when sent, must be a pinned version (400 otherwise).
Origin, when sent, must be in --allow-origin (403 otherwise: DNS-rebinding guard). Optional bearer
token: --token-env NAME (value read from that env var, never printed). Body cap: --max-body.

Usage:
    python http/mcp_http.py --config mcp-stdio.json [--handlers h.py] [--host 127.0.0.1] [--port 8770]
                            [--allow-origin http://localhost] [--token-env MCP_HTTP_TOKEN] [--max-body 1048576]
Exit codes: 0 stopped, 2 bad config.
"""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mcp_stdio  # noqa: E402

LOG = logging.getLogger("mcp-http")
ENDPOINT = "/mcp"


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, server: mcp_stdio.Server, allow_origins: List[str], token: Optional[str],
                 max_body: int):
        super().__init__(addr, Handler)
        self.mcp = server
        self.allow_origins = allow_origins
        self.token = token
        self.max_body = max_body
        self.sessions: Dict[str, mcp_stdio.Session] = {}
        self.lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server: McpHttpServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # stderr via logging, never stdout
        LOG.info("%s " + fmt, self.address_string(), *args)

    def _send(self, code: int, body: Optional[dict] = None, headers: Optional[Dict[str, str]] = None) -> None:
        data = b"" if body is None else json.dumps(body, separators=(",", ":"), default=str).encode("utf-8")
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _guard(self) -> bool:
        if self.path.split("?")[0] != ENDPOINT:
            self._send(404, {"error": "not found"})
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in self.server.allow_origins:
            self._send(403, {"error": "origin not allowed"})
            return False
        if self.server.token:
            got = self.headers.get("Authorization", "")
            if not hmac.compare_digest(got.encode(), ("Bearer " + self.server.token).encode()):
                self._send(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
                return False
        ver = self.headers.get("MCP-Protocol-Version")
        if ver and ver not in mcp_stdio.SUPPORTED_VERSIONS:
            self._send(400, {"error": f"unsupported MCP-Protocol-Version {ver}"})
            return False
        return True

    def do_GET(self):  # noqa: N802
        if self._guard():
            self._send(405, {"error": "SSE stream not implemented by this transport"}, {"Allow": "POST, DELETE"})

    def do_DELETE(self):  # noqa: N802
        if not self._guard():
            return
        sid = self.headers.get("Mcp-Session-Id", "")
        with self.server.lock:
            existed = self.server.sessions.pop(sid, None) is not None
        self._send(200 if existed else 404, {"terminated": existed})

    def do_POST(self):  # noqa: N802
        if not self._guard():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > self.server.max_body:
            self._send(413, {"error": "body too large or bad Content-Length"})
            return
        raw = self.rfile.read(length).decode("utf-8", "replace")
        try:
            msg = json.loads(raw)
        except ValueError:
            self._send(400, mcp_stdio._error(None, mcp_stdio.PARSE_ERROR, "parse error"))
            return
        is_init = isinstance(msg, dict) and msg.get("method") == "initialize"
        sid = self.headers.get("Mcp-Session-Id")
        extra: Dict[str, str] = {}
        if is_init:
            session = mcp_stdio.Session()
            sid = secrets.token_hex(16)
            extra["Mcp-Session-Id"] = sid
        else:
            if not sid:
                self._send(400, mcp_stdio._error(None, mcp_stdio.INVALID_REQUEST, "missing Mcp-Session-Id"))
                return
            with self.server.lock:
                session = self.server.sessions.get(sid)  # type: ignore[assignment]
            if session is None:
                self._send(404, mcp_stdio._error(None, mcp_stdio.INVALID_REQUEST, "unknown session"))
                return
        if isinstance(msg, list):
            resp = mcp_stdio._error(None, mcp_stdio.INVALID_REQUEST, "JSON-RPC batches are not supported")
        else:
            resp = self.server.mcp.handle(msg, session)
        if is_init and resp is not None and "result" in resp:
            with self.server.lock:
                self.server.sessions[sid] = session  # type: ignore[index]
        if resp is None:
            self._send(202, None, extra)
        else:
            self._send(200, resp, extra)


def make_server(server: mcp_stdio.Server, host: str = "127.0.0.1", port: int = 8770,
                allow_origins: Optional[List[str]] = None, token: Optional[str] = None,
                max_body: int = 1048576) -> McpHttpServer:
    return McpHttpServer((host, port), server, allow_origins or [], token, max_body)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="MCP Streamable HTTP (POST only) transport")
    ap.add_argument("--config")
    ap.add_argument("--handlers", action="append", default=[])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--allow-origin", action="append", default=[])
    ap.add_argument("--token-env")
    ap.add_argument("--max-body", type=int, default=1048576)
    a = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        srv = mcp_stdio.build_server(a.config, a.handlers)
    except mcp_stdio.ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    token = None
    if a.token_env:
        token = os.environ.get(a.token_env)
        if not token:
            print(f"env var {a.token_env} is not set", file=sys.stderr)
            return 2
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        LOG.warning("binding %s: this transport has no TLS; put a reviewed proxy in front of it", a.host)
    httpd = make_server(srv, a.host, a.port, a.allow_origin, token, a.max_body)
    LOG.info("MCP HTTP on http://%s:%d%s (POST only; SSE not implemented)", a.host, httpd.server_address[1],
             ENDPOINT)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
