#!/usr/bin/env python3
"""service.py - the smallest production-shaped HTTP service, standard library only.

Answers "what is the least I can deploy that an operator, a load balancer and a smoke test will all
accept?". No framework: http.server.ThreadingHTTPServer, a twelve-line router, and the operational
contract every service in this toolkit shares (see ../README.md and ../contract.openapi.json):

    GET /healthz   200 {"status":"ok"}                                   - the process is alive
    GET /readyz    200|503 {"status":"ready|not_ready","checks":[...]}   - send it traffic?
    GET /version   {"name","version","commit","build_time"}              - what is running?

plus an example resource, /api/v1/items (GET list, GET by id, POST with JSON validation).

Production shape, all in this one file:
    - config validated at startup; every error listed at once, exit 2 (fail fast, fail closed)
    - JSON-lines logs, one per request, with a correlation id taken from X-Correlation-ID or a W3C
      traceparent, or minted, and echoed on the response
    - a socket timeout per request and a body size cap (408 / 413)
    - pluggable readiness checks: any callable returning bool or (bool, detail)
    - graceful shutdown on SIGTERM/SIGINT: /readyz flips to not_ready, wait drain_delay_s so the
      load balancer notices, stop accepting, wait for in-flight requests up to shutdown_grace_s

Usage:
    python service.py [--config service.json] [--port N] [--check-config]

Inputs:
    --config        JSON config (copy ../service-skeleton.example.json). Optional.
    env overrides   SERVICE_NAME, SERVICE_VERSION, SERVICE_COMMIT, SERVICE_BUILD_TIME, SERVICE_ENV,
                    SERVICE_HOST, SERVICE_PORT, SERVICE_LOG_LEVEL - env wins over the file, so the
                    same image runs everywhere and only the environment changes.
    --port          overrides both (0 = ephemeral, useful for tests)
    --check-config  validate, print the effective config, exit

Outputs:
    JSON-lines logs on stdout. HTTP on host:port.

Exit codes: 0 clean shutdown, 2 invalid config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULTS: Dict[str, Any] = {
    "name": "example-service",
    "version": "0.0.0",
    "commit": "unknown",
    "build_time": "unknown",
    "env": "local",
    "host": "127.0.0.1",
    "port": 8080,
    "log_level": "info",
    "request_timeout_s": 10.0,
    "max_body_bytes": 65536,
    "drain_delay_s": 0.0,
    "shutdown_grace_s": 10.0,
}
ENV_MAP = {
    "SERVICE_NAME": "name", "SERVICE_VERSION": "version", "SERVICE_COMMIT": "commit",
    "SERVICE_BUILD_TIME": "build_time", "SERVICE_ENV": "env", "SERVICE_HOST": "host",
    "SERVICE_PORT": "port", "SERVICE_LOG_LEVEL": "log_level",
}
LEVELS = {"debug": 10, "info": 20, "warn": 30, "error": 40}
CID_OK = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


# ----------------------------------------------------------------------------------------- config
def validate_config(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Return (config, errors). Every problem is reported, not just the first."""
    errors: List[str] = []
    unknown = sorted(set(raw) - set(DEFAULTS) - {"$comment"})
    for k in unknown:
        errors.append(f"unknown key: {k}")
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    for key in ("name", "version", "commit", "build_time", "env", "host"):
        if not isinstance(cfg[key], str) or not cfg[key].strip():
            errors.append(f"{key}: must be a non-empty string")
    if isinstance(cfg["name"], str) and not re.match(r"^[a-z][a-z0-9-]{0,62}$", cfg["name"]):
        errors.append("name: lowercase letters, digits and '-', starting with a letter")
    try:
        cfg["port"] = int(cfg["port"])
        if not 0 <= cfg["port"] <= 65535:
            errors.append("port: must be 0..65535")
    except (TypeError, ValueError):
        errors.append(f"port: not an integer: {cfg['port']!r}")
    if cfg["log_level"] not in LEVELS:
        errors.append(f"log_level: one of {sorted(LEVELS)}")
    for key, lo in (("request_timeout_s", 0.001), ("drain_delay_s", 0.0), ("shutdown_grace_s", 0.0)):
        try:
            cfg[key] = float(cfg[key])
            if cfg[key] < lo:
                errors.append(f"{key}: must be >= {lo}")
        except (TypeError, ValueError):
            errors.append(f"{key}: not a number: {cfg[key]!r}")
    try:
        cfg["max_body_bytes"] = int(cfg["max_body_bytes"])
        if cfg["max_body_bytes"] < 1:
            errors.append("max_body_bytes: must be >= 1")
    except (TypeError, ValueError):
        errors.append(f"max_body_bytes: not an integer: {cfg['max_body_bytes']!r}")
    return cfg, errors


def load_config(path: Optional[str], environ: Optional[Dict[str, str]] = None) -> Tuple[Dict[str, Any], List[str]]:
    raw: Dict[str, Any] = {}
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as exc:
            return dict(DEFAULTS), [f"config file {path}: {exc}"]
        if not isinstance(raw, dict):
            return dict(DEFAULTS), [f"config file {path}: top level must be an object"]
    env = os.environ if environ is None else environ
    for var, key in ENV_MAP.items():
        if env.get(var):
            raw[key] = env[var]
    return validate_config(raw)


# ---------------------------------------------------------------------------------------- logging
def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class JsonLog:
    """One JSON object per line; field names follow log-kit's SCHEMA.md."""

    def __init__(self, cfg: Dict[str, Any], stream=None):
        self.cfg, self.stream, self.lock = cfg, stream or sys.stdout, threading.Lock()
        self.threshold = LEVELS.get(cfg.get("log_level", "info"), 20)

    def log(self, level: str, msg: str, **fields: Any) -> None:
        if LEVELS[level] < self.threshold:
            return
        rec = {"ts": utc_now(), "level": level, "msg": msg, "service": self.cfg["name"],
               "version": self.cfg["version"], "env": self.cfg["env"]}
        rec.update({k: v for k, v in fields.items() if v is not None})
        line = json.dumps(rec, default=str, separators=(",", ":"))
        with self.lock:
            self.stream.write(line + "\n")
            self.stream.flush()


def correlation_from(headers) -> Tuple[str, Optional[str], str]:
    """(correlation_id, parent_span_id, source). Accept a sane X-Correlation-ID, else the trace id
    of a valid traceparent, else mint one. A malformed header is ignored, never echoed back."""
    cid = (headers.get("X-Correlation-ID") or "").strip()
    if CID_OK.match(cid):
        return cid, None, "header"
    m = TRACEPARENT.match((headers.get("traceparent") or "").strip().lower())
    if m and m.group(1) != "0" * 32:
        return m.group(1), m.group(2), "traceparent"
    return uuid.uuid4().hex, None, "minted"


# ------------------------------------------------------------------------------------- readiness
Check = Callable[[], Any]


def run_checks(checks: Dict[str, Check]) -> List[Dict[str, Any]]:
    out = []
    for name, fn in checks.items():
        start = time.perf_counter()
        try:
            res = fn()
            ok, detail = (res if isinstance(res, tuple) else (bool(res), ""))
        except Exception as exc:  # a failing check must never take down the probe
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        out.append({"name": name, "ok": bool(ok), "ms": round((time.perf_counter() - start) * 1000, 2),
                    "detail": str(detail)})
    return out


# ---------------------------------------------------------------------------- example resource
class ItemStore:
    """In-memory stand-in for a real repository. Replace with your data layer."""

    def __init__(self):
        self.lock, self.items, self.next_id = threading.Lock(), {}, 1

    def list(self) -> List[Dict[str, Any]]:
        with self.lock:
            return [self.items[k] for k in sorted(self.items)]

    def get(self, item_id: int) -> Optional[Dict[str, Any]]:
        with self.lock:
            return self.items.get(item_id)

    def add(self, data: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            item = {"id": self.next_id, "name": data["name"], "quantity": data.get("quantity", 0),
                    "tags": data.get("tags", [])}
            self.items[self.next_id] = item
            self.next_id += 1
            return item


def validate_item(body: Any) -> List[str]:
    if not isinstance(body, dict):
        return ["body: must be a JSON object"]
    errs = [f"{k}: unknown field" for k in sorted(set(body) - {"name", "quantity", "tags"})]
    name = body.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        errs.append("name: required string, 1..100 characters")
    if "quantity" in body and (type(body["quantity"]) is not int or body["quantity"] < 0):
        errs.append("quantity: integer >= 0")
    if "tags" in body and (not isinstance(body["tags"], list)
                           or not all(isinstance(t, str) and t for t in body["tags"])
                           or len(body["tags"]) > 20):
        errs.append("tags: list of up to 20 non-empty strings")
    return errs


# ------------------------------------------------------------------------------------ the server
class HttpError(Exception):
    def __init__(self, status: int, message: str, errors: Optional[List[str]] = None):
        super().__init__(message)
        self.status, self.message, self.errors = status, message, errors


class Service:
    """State shared by all request threads."""

    def __init__(self, cfg: Dict[str, Any], checks: Optional[Dict[str, Check]] = None, stream=None):
        self.cfg, self.log = cfg, JsonLog(cfg, stream)
        self.checks: Dict[str, Check] = dict(checks or {})
        self.store = ItemStore()
        self.draining = threading.Event()
        self.inflight, self.inflight_cv = 0, threading.Condition()
        self.routes: List[Tuple[str, "re.Pattern[str]", Callable]] = []
        self.route("GET", r"/healthz", lambda h, m: (200, {"status": "ok"}))
        self.route("GET", r"/readyz", self.readyz)
        self.route("GET", r"/version", lambda h, m: (200, {k: cfg[k] for k in
                                                             ("name", "version", "commit", "build_time")}))
        self.route("GET", r"/api/v1/items", lambda h, m: (200, {"items": self.store.list()}))
        self.route("GET", r"/api/v1/items/(\d+)", self.get_item)
        self.route("POST", r"/api/v1/items", self.post_item)

    def route(self, method: str, pattern: str, handler: Callable) -> None:
        self.routes.append((method, re.compile("^" + pattern + "$"), handler))

    def resolve(self, method: str, path: str):
        allowed = []
        for m, rx, fn in self.routes:
            match = rx.match(path)
            if match:
                if m == method:
                    return fn, match
                allowed.append(m)
        if allowed:
            raise HttpError(405, "method not allowed", sorted(set(allowed)))
        raise HttpError(404, "not found")

    def readyz(self, h, m):
        results = run_checks(self.checks)
        if self.draining.is_set():
            results.insert(0, {"name": "shutdown", "ok": False, "ms": 0.0, "detail": "draining"})
        ok = all(r["ok"] for r in results)
        return (200 if ok else 503), {"status": "ready" if ok else "not_ready", "checks": results}

    def get_item(self, h, m):
        item = self.store.get(int(m.group(1)))
        if item is None:
            raise HttpError(404, "item not found")
        return 200, item

    def post_item(self, h, m):
        body = h.read_json()
        errs = validate_item(body)
        if errs:
            raise HttpError(400, "invalid item", errs)
        return 201, self.store.add(body)

    # in-flight accounting, so shutdown can drain
    def enter(self) -> None:
        with self.inflight_cv:
            self.inflight += 1

    def leave(self) -> None:
        with self.inflight_cv:
            self.inflight -= 1
            self.inflight_cv.notify_all()

    def wait_drained(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self.inflight_cv:
            while self.inflight > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self.inflight_cv.wait(left)
        return True


class Handler(BaseHTTPRequestHandler):
    server_version = "service"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    svc: Service  # set by make_server

    def setup(self):
        self.timeout = self.svc.cfg["request_timeout_s"]
        super().setup()

    def log_message(self, fmt, *args):  # replace the stderr access log with JSON lines
        pass

    def read_json(self) -> Any:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise HttpError(415, "Content-Type must be application/json")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise HttpError(400, "bad Content-Length")
        if length > self.svc.cfg["max_body_bytes"]:
            self.close_connection = True
            raise HttpError(413, f"body exceeds {self.svc.cfg['max_body_bytes']} bytes")
        try:
            raw = self.rfile.read(length)
        except socket.timeout:
            self.close_connection = True
            raise HttpError(408, "request body not received in time")
        try:
            return json.loads(raw.decode("utf-8") or "null")
        except (UnicodeDecodeError, ValueError) as exc:
            raise HttpError(400, "body is not valid JSON", [str(exc)])

    def handle_any(self):
        svc, start = self.svc, time.perf_counter()
        cid, parent, source = correlation_from(self.headers)
        span = uuid.uuid4().hex[:16]
        path = self.path.split("?", 1)[0]
        svc.enter()
        status, err = 500, None
        try:
            try:
                fn, match = svc.resolve(self.command, path)
                status, body = fn(self, match)
            except HttpError as exc:
                status, body = exc.status, {"error": exc.message}
                if exc.errors:
                    body["errors" if status != 405 else "allow"] = exc.errors
            except Exception as exc:
                status, body, err = 500, {"error": "internal error"}, exc
            payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Correlation-ID", cid)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 405:
                self.send_header("Allow", ", ".join(body.get("allow", [])))
            if svc.draining.is_set() or self.close_connection:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        finally:
            svc.leave()
            fields = {"event": "http.request", "correlation_id": cid, "span_id": span,
                      "parent_span_id": parent, "cid_source": source, "method": self.command,
                      "path": path, "status": status,
                      "duration_ms": round((time.perf_counter() - start) * 1000, 2)}
            if err is not None:
                fields.update({"err.type": type(err).__name__, "err.msg": str(err)})
            level = "error" if status >= 500 else ("warn" if status >= 400 else "info")
            if path in ("/healthz", "/readyz") and status < 400:
                level = "debug"  # probes would otherwise drown the log
            svc.log.log(level, f"{self.command} {path} {status}", **fields)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = handle_any


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, svc: Service):
        handler = type("BoundHandler", (Handler,), {"svc": svc})
        super().__init__((svc.cfg["host"], svc.cfg["port"]), handler)
        self.svc = svc

    @property
    def port(self) -> int:
        return self.server_address[1]

    def graceful_stop(self) -> bool:
        """Flip readiness, wait for the balancer, stop accepting, drain. True if fully drained."""
        svc = self.svc
        svc.draining.set()
        svc.log.log("info", "shutdown: readiness off", event="shutdown.begin")
        time.sleep(svc.cfg["drain_delay_s"])
        self.shutdown()
        drained = svc.wait_drained(svc.cfg["shutdown_grace_s"])
        self.server_close()
        svc.log.log("info" if drained else "warn", "shutdown: complete", event="shutdown.end",
                    drained=drained, inflight=svc.inflight)
        return drained


def make_server(cfg: Dict[str, Any], checks: Optional[Dict[str, Check]] = None, stream=None) -> Server:
    return Server(Service(cfg, checks, stream))


def default_checks() -> Dict[str, Check]:
    """Replace with real dependencies: a DB ping, a queue connection, a file mount."""
    return {"config_loaded": lambda: (True, "")}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config")
    ap.add_argument("--port", type=int)
    ap.add_argument("--check-config", action="store_true")
    args = ap.parse_args(argv)
    cfg, errors = load_config(args.config)
    if args.port is not None:
        cfg["port"] = args.port
    if errors:
        for e in errors:
            print(f"config error: {e}", file=sys.stderr)
        return 2
    if args.check_config:
        print(json.dumps(cfg, indent=2))
        return 0
    server = make_server(cfg, default_checks())
    stop = threading.Event()

    def on_signal(signum, _frame):
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, on_signal)
        except (ValueError, OSError):
            pass
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    server.svc.log.log("info", f"listening on {cfg['host']}:{server.port}", event="startup",
                       port=server.port)
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    server.graceful_stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
