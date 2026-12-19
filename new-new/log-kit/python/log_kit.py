"""log_kit.py - JSON-lines logging for Python services, per ../SCHEMA.md. Standard library only.

Answers "how do I get one greppable, joinable, secret-free log line per event, with the same
correlation id across every service a request touches?".

    import logging, log_kit
    log_kit.setup(service="orders-api", version="1.4.0", env="prod")
    log = logging.getLogger(__name__)

    with log_kit.bind(headers=request_headers):          # accept or mint the correlation id
        log.info("order accepted", extra={"event": "order.accepted", "order_id": 42})
        with log_kit.timed(log, "db.query"):              # logs duration_ms on exit
            ...
        log_kit.http_request("https://downstream.example.com/x")  # propagates the id

Pieces:
    JsonFormatter   logging.Formatter -> one JSON object per line; extra={...} keys become fields;
                    exc_info -> err.type / err.msg / err.stack; everything passes through Redactor
    Redactor        deny-listed keys and secret-looking values become "[REDACTED]"
    bind()          context manager: sets correlation_id (+ a fresh span_id) in contextvars, so it
                    follows threads you hand it to via contextvars.copy_context() and every asyncio task
    outgoing_headers() / http_request()   X-Correlation-ID + traceparent for the next hop
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import hashlib
import json
import logging
import os
import re
import sys
import time
import traceback
import urllib.request
import uuid
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

REDACTED = "[REDACTED]"
DEFAULT_DENY_KEYS = ["password", "passwd", "pwd", "secret", "token", "authorization", "api_key",
                     "apikey", "cookie", "set-cookie", "private_key", "client_secret", "credential",
                     "session", "ssn", "x-api-key"]
DEFAULT_ALLOW_KEYS = ["token_count", "tokens", "input_tokens", "output_tokens", "session_count"]
DEFAULT_VALUE_PATTERNS = [
    r"\bbearer\s+[a-z0-9._~+/=-]{8,}",
    r"\b(proxy-)?authorization\s*[:=]\s*\S+(\s+[a-z0-9._~+/=-]{8,})?",
    r"\beyJ[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}\.[a-z0-9_-]{5,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bgh[pousr]_[a-z0-9]{30,}",
    r"\bxox[abprs]-[a-z0-9-]{10,}",
    r"\bsk-[a-z0-9_-]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[=:]\s*[^\s,;&\"']+",
    r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s/]+@",
]
LEVEL_NAMES = {logging.DEBUG: "debug", logging.INFO: "info", logging.WARNING: "warn",
               logging.ERROR: "error", logging.CRITICAL: "fatal"}
CID_OK = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "taskName"}
CORE = ("ts", "level", "msg", "service", "version", "env", "correlation_id", "span_id")

_cid: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("correlation_id", default=None)
_span: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("span_id", default=None)
_parent: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("parent_span_id", default=None)


# ------------------------------------------------------------------------------------ redaction
def _norm(key: str) -> str:
    return re.sub(r"[-_\s]", "", key.lower())


class Redactor:
    """Key-based and value-based redaction. A key is denied when its normalised form contains any
    normalised deny term (db_password, X-Api-Key, refreshToken) unless it is exactly an allow key."""

    def __init__(self, deny_keys: Iterable[str] = DEFAULT_DENY_KEYS, value_patterns: Iterable[str] = DEFAULT_VALUE_PATTERNS,
                 allow_keys: Iterable[str] = DEFAULT_ALLOW_KEYS):
        self.deny = [_norm(k) for k in deny_keys]
        self.allow = {_norm(k) for k in allow_keys}
        self.patterns = [re.compile(p, re.IGNORECASE) for p in value_patterns]

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any]) -> "Redactor":
        r = cfg.get("redaction", cfg)
        return cls(r.get("deny_keys", DEFAULT_DENY_KEYS), r.get("value_patterns", DEFAULT_VALUE_PATTERNS),
                   r.get("allow_keys", DEFAULT_ALLOW_KEYS))

    def key_denied(self, key: str) -> bool:
        n = _norm(str(key))
        return n not in self.allow and any(d and d in n for d in self.deny)

    def text(self, s: str) -> str:
        for p in self.patterns:
            s = p.sub(REDACTED, s)
        return s

    def value(self, v: Any, depth: int = 0) -> Any:
        if depth > 8:
            return "[TRUNCATED]"
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, Mapping):
            return {k: (REDACTED if self.key_denied(k) else self.value(x, depth + 1)) for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [self.value(x, depth + 1) for x in v]
        if v is None or isinstance(v, (bool, int, float)):
            return v
        return self.text(str(v))


# ---------------------------------------------------------------------------------- correlation
def mint_correlation_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return uuid.uuid4().hex[:16]


def from_headers(headers: Optional[Mapping[str, str]]) -> Tuple[str, Optional[str], str]:
    """(correlation_id, parent_span_id, source) from inbound headers, case-insensitively."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    cid = h.get("x-correlation-id", "").strip()
    if CID_OK.match(cid):
        return cid, None, "header"
    m = TRACEPARENT.match(h.get("traceparent", "").strip().lower())
    if m and m.group(1) != "0" * 32:
        return m.group(1), m.group(2), "traceparent"
    return mint_correlation_id(), None, "minted"


@contextlib.contextmanager
def bind(correlation_id: Optional[str] = None, headers: Optional[Mapping[str, str]] = None) -> Iterator[str]:
    """Set the correlation id for this context: explicit id > inbound headers > minted."""
    parent = None
    if correlation_id is None or not CID_OK.match(correlation_id):
        correlation_id, parent, _ = from_headers(headers)
    tokens = (_cid.set(correlation_id), _span.set(new_span_id()), _parent.set(parent))
    try:
        yield correlation_id
    finally:
        _parent.reset(tokens[2])
        _span.reset(tokens[1])
        _cid.reset(tokens[0])


def current() -> Dict[str, Optional[str]]:
    return {"correlation_id": _cid.get(), "span_id": _span.get(), "parent_span_id": _parent.get()}


def trace_id_for(cid: str) -> str:
    """traceparent needs 32 hex. A hex correlation id is used as is; anything else is hashed, and
    X-Correlation-ID still carries the original (it wins on the receiving side)."""
    return cid if HEX32.match(cid) else hashlib.sha256(cid.encode()).hexdigest()[:32]


def outgoing_headers(extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    cid = _cid.get() or mint_correlation_id()
    span = _span.get() or new_span_id()
    out = dict(extra or {})
    out["X-Correlation-ID"] = cid
    out["traceparent"] = f"00-{trace_id_for(cid)}-{span}-01"
    return out


def http_request(url: str, method: str = "GET", data: Optional[bytes] = None,
                 headers: Optional[Mapping[str, str]] = None, timeout: float = 10.0, opener=None):
    """urllib call with correlation headers injected. Returns the response object (caller closes)."""
    req = urllib.request.Request(url, data=data, method=method, headers=outgoing_headers(headers))
    return (opener or urllib.request.build_opener()).open(req, timeout=timeout)


# ------------------------------------------------------------------------------------ formatter
def rfc3339(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, version: str = "0.0.0", env: str = "local",
                 redactor: Optional[Redactor] = None, static: Optional[Mapping[str, Any]] = None):
        super().__init__()
        self.service, self.version, self.env = service, version, env
        self.redactor = redactor or Redactor()
        self.static = dict(static or {})

    def format(self, record: logging.LogRecord) -> str:
        ctx = current()
        rec: Dict[str, Any] = {
            "ts": rfc3339(record.created),
            "level": LEVEL_NAMES.get(record.levelno, record.levelname.lower()),
            "msg": self.redactor.text(record.getMessage()),
            "service": self.service, "version": self.version, "env": self.env,
        }
        if ctx["correlation_id"]:
            rec["correlation_id"] = ctx["correlation_id"]
            rec["span_id"] = ctx["span_id"]
            if ctx["parent_span_id"]:
                rec["parent_span_id"] = ctx["parent_span_id"]
        rec["logger"] = record.name
        rec.update(self.redactor.value(self.static))
        for k, v in record.__dict__.items():
            if k in RESERVED or k.startswith("_") or k in CORE[:6]:
                continue
            rec[k] = REDACTED if self.redactor.key_denied(k) else self.redactor.value(v)
        if record.exc_info and record.exc_info[0] is not None:
            etype, evalue, etb = record.exc_info
            rec["err.type"] = etype.__name__
            rec["err.msg"] = self.redactor.text(str(evalue))
            rec["err.stack"] = self.redactor.text("".join(traceback.format_exception(etype, evalue, etb)))
        return json.dumps(rec, default=str, ensure_ascii=False, separators=(",", ":"))


def setup(service: str, version: str = "0.0.0", env: Optional[str] = None, level: str = "info",
          stream=None, redactor: Optional[Redactor] = None, logger: Optional[logging.Logger] = None) -> logging.Logger:
    """Replace the handlers on `logger` (default: root) with one JSON-lines stream handler."""
    target = logger or logging.getLogger()
    for h in list(target.handlers):
        target.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(service, version, env or os.environ.get("SERVICE_ENV", "local"), redactor))
    target.addHandler(handler)
    target.setLevel({"debug": logging.DEBUG, "info": logging.INFO, "warn": logging.WARNING,
                     "error": logging.ERROR, "fatal": logging.CRITICAL}[level])
    return target


@contextlib.contextmanager
def timed(logger: logging.Logger, event: str, msg: Optional[str] = None, **fields: Any) -> Iterator[Dict[str, Any]]:
    """Log `event` with duration_ms when the block exits; at error level with err.* if it raised."""
    start, extra = time.perf_counter(), dict(fields)
    try:
        yield extra
    except BaseException:
        extra.update(event=event, duration_ms=round((time.perf_counter() - start) * 1000, 2))
        logger.error(msg or f"{event} failed", exc_info=True, extra=extra)
        raise
    extra.update(event=event, duration_ms=round((time.perf_counter() - start) * 1000, 2))
    logger.info(msg or event, extra=extra)


def load_config(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


__all__: List[str] = ["Redactor", "JsonFormatter", "setup", "bind", "current", "from_headers", "outgoing_headers",
                      "http_request", "timed", "mint_correlation_id", "new_span_id", "trace_id_for", "REDACTED"]
