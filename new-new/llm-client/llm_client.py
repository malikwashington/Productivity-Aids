#!/usr/bin/env python3
"""llm_client.py - one provider-neutral LLM call, with retries, local cost, a budget and replayable tests.

Answers "can I call a model from a locked-down box with nothing but the standard library, and prove
afterwards what was sent, what it cost and that the tests never touched the network?".

One Request shape in, one Response shape out. Provider specifics live in vendor adapters
(anthropic/, bedrock/, azure-openai/, vertex/, openai-compatible/, ollama/), each a file with
build_request(Request, cfg) -> (url, headers, body) and parse_response(json) -> Response.

Modes
    live     real HTTP call
    mock     serve fixtures/<request_sha256>.json (or a mock_responder callable); never the network
    record   real HTTP call, then save a cassette with auth headers stripped (and an optional redact hook)
    replay   serve cassettes/<request_sha256>.json; a miss is an error, never a live call

Usage:
    python llm_client.py ask "prompt" [--config cfg.json] [--model M] [--mode mock|live|record|replay]
                                      [--system TEXT] [--max-tokens N] [--budget-usd X] [--json]
    python llm_client.py models [--config cfg.json] [--pricing pricing.json]
    python llm_client.py cost   --ledger ledger.jsonl        (settled spend, plus open budget reserves)
    python llm_client.py release RESERVE_ID --ledger ledger.jsonl [--apply]
                                      (close a reserve a crashed call left open; preview by default)
    python llm_client.py hash   "prompt" [--config cfg.json] [--model M]   (prints the fixture key)

Inputs:
    --config   llm-client.example.json shape. Holds env-var NAMES for secrets, never values.
    pricing    pricing.example.json: per-million-token prices you must fill in. Unpriced = cost unknown.

Outputs:
    stdout     the response text (or the Response as JSON with --json)
    ledger     JSONL, one line per billable (live/record) call, cost as a decimal string; `cost` sums
               it. With a budget, reserve/release lines hold the budget for calls in flight.
    cassettes  record mode only; request/response pairs with no credentials

Exit codes: 0 ok, 1 call failed / budget refused / replay or mock miss, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import http.client
import importlib.util
import json
import os
import random
import re
import sys
import time
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402
VERSION = "0.1.0"
PROVIDERS = {
    "anthropic": "anthropic/adapter.py",
    "bedrock": "bedrock/adapter.py",
    "azure-openai": "azure-openai/adapter.py",
    "vertex": "vertex/adapter.py",
    "openai-compatible": "openai-compatible/adapter.py",
    "ollama": "ollama/adapter.py",
}
RETRY_STATUS = {408, 409, 429, 529}
SECRET_HEADER = re.compile(r"auth|key|token|secret|cookie|signature|credential|x-amz-", re.I)
DEFAULTS = {
    "provider": "anthropic",
    "model": "claude-sonnet-5-5",
    "mode": "mock",
    "timeouts": {"connect_s": 10, "read_s": 300},
    "retry": {"max_attempts": 4, "base_delay_s": 1.0, "max_delay_s": 30.0, "budget_s": 600},
    "pricing": "pricing.example.json",
    "budget_usd": None,
    "ledger": None,
    "fixtures_dir": "fixtures",
    "cassettes_dir": "cassettes",
    "cache_dir": None,
    "pre_send": None,
    "cassette_redact": None,
    "audit": None,
    "mock_default": None,
}


class LLMError(Exception):
    """A call failed. `status` is the HTTP status when there was one."""

    def __init__(self, msg: str, status: Optional[int] = None, retryable: bool = False):
        super().__init__(msg)
        self.status = status
        self.retryable = retryable


class ConfigError(LLMError):
    pass


class BudgetExceeded(LLMError):
    pass


class FixtureMiss(LLMError):
    pass


# --------------------------------------------------------------------------------------- data shapes
@dataclass
class Request:
    """Provider-neutral request. `messages` use the Anthropic shape (role + str or content blocks:
    text / tool_use / tool_result); adapters translate. `metadata` (actor, purpose, approval_ref...)
    goes to the audit hook and is NOT part of the hash. `extra` is a provider-specific passthrough
    merged into the body (tool_choice, response_format, anthropic_beta ...)."""
    model: str
    messages: List[Dict[str, Any]]
    system: Any = None
    tools: Optional[List[Dict[str, Any]]] = None
    max_tokens: int = 1024
    temperature: Optional[float] = None
    metadata: Optional[Dict[str, Any]] = None
    extra: Optional[Dict[str, Any]] = None


@dataclass
class Response:
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    stop_reason: Optional[str] = None
    usage: Dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0,
                                                           "cache_read": 0, "cache_write": 0})
    cost_usd: Optional[float] = None       # float for callers; the ledger keeps the exact decimal
    latency_ms: int = 0
    request_sha256: str = ""
    provider: str = ""
    model: str = ""
    raw: Any = None

    def to_dict(self) -> dict:
        return asdict(self)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def request_sha256(req: Request, provider: str) -> str:
    """Canonical-JSON hash of everything that changes the model's answer. Metadata is excluded."""
    return sha256_text(canonical({
        "provider": provider, "model": req.model, "system": req.system, "messages": req.messages,
        "tools": req.tools, "max_tokens": req.max_tokens, "temperature": req.temperature,
        "extra": req.extra}))


def response_sha256(resp: Response) -> str:
    return sha256_text(canonical({"text": resp.text, "tool_calls": resp.tool_calls}))


def norm_usage(u: Optional[dict]) -> Dict[str, int]:
    u = u or {}
    return {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read", "cache_write")}


def response_from_dict(d: dict) -> Response:
    known = {k: d[k] for k in Response.__dataclass_fields__ if k in d}
    r = Response(**known)
    r.usage = norm_usage(r.usage)
    return r


# --------------------------------------------------------------------------------------- loading
def load_file_module(path: Path, name: str):
    """Import a .py file by path. Adapters get Response/helpers injected before they execute."""
    if not path.is_file():
        raise ConfigError(f"module file not found: {path}")
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    mod.Response = Response
    mod.norm_usage = norm_usage
    mod.LLMError = LLMError
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_ADAPTERS: Dict[str, Any] = {}


def load_adapter(provider: str):
    if provider not in PROVIDERS:
        raise ConfigError(f"unknown provider {provider!r}; known: {', '.join(sorted(PROVIDERS))}")
    if provider not in _ADAPTERS:
        _ADAPTERS[provider] = load_file_module(HERE / PROVIDERS[provider],
                                               "llm_adapter_" + provider.replace("-", "_"))
    return _ADAPTERS[provider]


def load_hook(spec: Any, base: Path) -> Optional[Callable]:
    """A hook is a callable, or "path/to/file.py:function" (relative to the config's folder)."""
    if spec is None or callable(spec):
        return spec
    if not isinstance(spec, str) or ".py:" not in spec:
        raise ConfigError(f"hook must be 'file.py:function', got {spec!r}")
    file_part, func = spec.rsplit(":", 1)
    p = Path(file_part)
    if not p.is_absolute():
        p = (base / p).resolve()
    mod = load_file_module(p, "llm_hook_" + hashlib.sha1(str(p).encode()).hexdigest()[:8])
    fn = getattr(mod, func, None)
    if not callable(fn):
        raise ConfigError(f"hook {spec!r}: {func} is not a callable in {p}")
    return fn


def load_pricing(path: Optional[Path]) -> dict:
    if path is None or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("per_million_tokens", {})


MILLION = Decimal(1_000_000)
USAGE_PRICE = {"input_tokens": "input", "output_tokens": "output",
               "cache_read": "cache_read", "cache_write": "cache_write"}


def _price(v) -> Optional[Decimal]:
    """A price as an exact Decimal: a number, or a numeric string such as "3.00". Placeholders
    ("<usd>"), booleans, negatives and non-finite values are not prices."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() and d >= 0 else None


def _row(pricing: dict, provider: str, model: str) -> Optional[dict]:
    row = pricing.get(f"{provider}/{model}") or pricing.get(model)
    return row if isinstance(row, dict) else None


def compute_cost(pricing: dict, provider: str, model: str, usage: Dict[str, int]) -> Optional[Decimal]:
    """Exact local cost in USD from per-million-token prices. None when the model is unpriced:
    no input or output price, or tokens of a kind (cache_read, cache_write) the row has no price
    for. Those are never billed at another kind's price."""
    row = _row(pricing, provider, model)
    if row is None or _price(row.get("input")) is None or _price(row.get("output")) is None:
        return None
    total = Decimal(0)
    for kind, key in USAGE_PRICE.items():
        n = int(usage.get(kind) or 0)
        if n:
            price = _price(row.get(key))
            if price is None:
                return None
            total += n * price
    return total / MILLION


def _wants_cache(req: "Request") -> bool:
    return "cache_control" in canonical([req.system, req.messages, req.tools, req.extra])


def estimate_max_cost(pricing: dict, provider: str, req: "Request") -> Optional[Decimal]:
    """The most this request can cost: its input tokens at the input price plus max_tokens at the
    output price. Input tokens are taken as the UTF-8 byte length of the prompt, an upper bound for
    byte-level tokenizers. None when the model is unpriced, or the request asks for prompt caching
    and the row has no cache price."""
    row = _row(pricing, provider, req.model)
    probe = {"input_tokens": 1, "output_tokens": 1}
    if _wants_cache(req):
        probe.update(cache_read=1, cache_write=1)
    if row is None or compute_cost(pricing, provider, req.model, probe) is None:
        return None
    prompt = len(canonical({"system": req.system, "messages": req.messages, "tools": req.tools}).encode("utf-8"))
    return (prompt * _price(row["input"]) + int(req.max_tokens) * _price(row["output"])) / MILLION


def _usd(v) -> Optional[Decimal]:
    """A ledger amount (decimal string, or a number from older ledgers) as a Decimal."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


# --------------------------------------------------------------------------------------- transport
def http_transport(method: str, url: str, headers: dict, body: bytes,
                   connect_s: float, read_s: float):
    """stdlib HTTP with separate connect and read timeouts. Returns (status, headers, body bytes)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("https", "http"):
        raise LLMError(f"unsupported URL scheme {u.scheme!r}")
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(u.hostname, u.port, timeout=connect_s)
    try:
        try:
            conn.connect()
        except OSError as e:
            raise LLMError(f"connect failed: {e.__class__.__name__}", retryable=True)
        conn.sock.settimeout(read_s)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        try:
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            data = r.read()
        except OSError as e:   # includes socket.timeout
            raise LLMError(f"read failed: {e.__class__.__name__}", retryable=True)
        return r.status, {k.lower(): v for k, v in r.getheaders()}, data
    finally:
        conn.close()


def retry_after_seconds(headers: dict) -> Optional[float]:
    ms = headers.get("retry-after-ms")
    if ms:
        try:
            return max(0.0, float(ms) / 1000.0)
        except ValueError:
            pass
    ra = headers.get("retry-after")
    if not ra:
        return None
    try:
        return max(0.0, float(ra))
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(ra)
            return max(0.0, (when - dt.datetime.now(dt.timezone.utc)).total_seconds())
        except (TypeError, ValueError):
            return None


def is_retryable_status(status: int) -> bool:
    return status in RETRY_STATUS or 500 <= status <= 599


def backoff_delay(attempt: int, base: float, cap: float, rng: random.Random) -> float:
    """Full-jitter exponential backoff: uniform(0, min(cap, base * 2**attempt))."""
    return rng.uniform(0, min(cap, base * (2 ** attempt)))


# --------------------------------------------------------------------------------------- client
def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Client:
    def __init__(self, config: Optional[dict] = None, *, base_dir: Optional[Path] = None,
                 transport: Optional[Callable] = None, mock_responder: Optional[Callable] = None,
                 pre_send: Optional[Callable] = None, audit: Any = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 rng: Optional[random.Random] = None):
        cfg = json.loads(json.dumps(DEFAULTS))
        for k, v in (config or {}).items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
        self.cfg = cfg
        self.base = Path(base_dir) if base_dir else HERE
        self.mode = cfg["mode"]
        if self.mode not in ("live", "mock", "record", "replay"):
            raise ConfigError(f"mode must be live|mock|record|replay, got {self.mode!r}")
        self.provider = cfg["provider"]
        if self.provider not in PROVIDERS:
            raise ConfigError(f"unknown provider {self.provider!r}")
        self.transport = transport or http_transport
        self.mock_responder = mock_responder
        self.sleep, self.clock = sleep, clock
        self.rng = rng or random.Random()
        self.pre_send = pre_send or load_hook(cfg.get("pre_send"), self.base)
        self.cassette_redact = load_hook(cfg.get("cassette_redact"), self.base)
        self.audit = audit if audit is not None else self._load_audit(cfg.get("audit"))
        self.pricing = cfg["pricing"] if isinstance(cfg["pricing"], dict) else \
            load_pricing(self._path(cfg["pricing"]))
        if isinstance(self.pricing, dict) and "per_million_tokens" in self.pricing:
            self.pricing = self.pricing["per_million_tokens"]

    @classmethod
    def from_config(cls, path_or_dict: Any, **kw) -> "Client":
        if isinstance(path_or_dict, dict):
            return cls(path_or_dict, **kw)
        p = Path(path_or_dict)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError(f"cannot read config {p}: {e}")
        kw.setdefault("base_dir", p.resolve().parent)
        return cls(data, **kw)

    # ---- helpers
    def _path(self, p: Optional[str]) -> Optional[Path]:
        if not p:
            return None
        q = Path(p)
        return q if q.is_absolute() else self.base / q

    def _load_audit(self, spec):
        """Audit is a callable(event), an object with .append(event), or {"path": ...} for the llm-audit module."""
        if spec is None:
            return None
        if callable(spec) or hasattr(spec, "append"):
            return spec
        if isinstance(spec, dict) and spec.get("path"):
            try:
                mod_path = resolve("llm-audit", start=HERE) / "llm_audit.py"
            except LookupError as exc:
                raise ConfigError(f"audit is configured but the llm-audit module was not found ({exc}); "
                                  "refusing to call without the audit trail (fail closed)")
            mod = load_file_module(mod_path, "llm_audit_sibling")
            opts = {k: v for k, v in spec.items() if k in ("content", "rotate")}
            return mod.AuditLog(str(self._path(spec["path"])), **opts)
        raise ConfigError(f"audit must be a callable or {{\"path\": ...}}, got {spec!r}")

    def ledger_total(self) -> Decimal:
        p = self._path(self.cfg.get("ledger"))
        return ledger_total(p) if p else Decimal(0)

    def _ledger_lock(self, p: Path):
        return ledger_lock(p)

    @staticmethod
    def _write_line(p: Path, row: dict):
        _write_line(p, row)

    def _ledger_append(self, resp: Response, cost: Optional[Decimal], reserve_id: Optional[str] = None):
        p = self._path(self.cfg.get("ledger"))
        if not p:
            return
        row = {"ts": _now(), "request_sha256": resp.request_sha256, "provider": resp.provider,
               "model": resp.model, "usage": resp.usage, "cost_usd": None if cost is None else str(cost)}
        if reserve_id is None:
            self._write_line(p, row)
            return
        row["reserve_id"] = reserve_id
        with self._ledger_lock(p):
            self._write_line(p, row)

    def _reserve(self, req: Request, sha: str) -> Optional[str]:
        """With a budget, hold the request's estimated maximum cost in the ledger before sending.
        Returns the reserve id to settle or release, or None when no budget applies."""
        budget = self.cfg.get("budget_usd")
        if budget is None or self.mode in ("mock", "replay"):
            return None
        limit = _usd(budget)
        if limit is None:
            raise ConfigError(f"budget_usd must be a number, got {budget!r}")
        p = self._path(self.cfg.get("ledger"))
        if not p:
            raise ConfigError("budget_usd is set but no ledger is configured; the budget is kept in "
                              "the ledger, so refusing (set \"ledger\")")
        est = estimate_max_cost(self.pricing, self.provider, req)
        if est is None:
            raise BudgetExceeded(f"a budget is set but {self.provider}/{req.model} has no price in the "
                                 "pricing file for this request; refusing (fill in pricing first)")
        with self._ledger_lock(p):
            committed = ledger_committed(p)
            if committed + est > limit:
                raise BudgetExceeded(f"budget ${limit:.4f}: spent or reserved ${committed:.6f}, this call "
                                     f"may cost up to ${est:.6f}; refusing the call")
            rid = uuid.uuid4().hex
            self._write_line(p, {"ts": _now(), "kind": "reserve", "id": rid, "request_sha256": sha,
                                 "reserve_usd": str(est)})
        return rid

    def _release(self, rid: str):
        p = self._path(self.cfg["ledger"])
        with self._ledger_lock(p):
            self._write_line(p, {"ts": _now(), "kind": "release", "id": rid})

    def _fixture(self, folder_key: str, sha: str) -> Path:
        return self._path(self.cfg[folder_key]) / f"{sha}.json"

    # ---- the call
    def call(self, req: Request) -> Response:
        if not req.model:
            req.model = self.cfg["model"]
        if self.pre_send:
            out = self.pre_send(req)
            req = out if out is not None else req
        sha = request_sha256(req, self.provider)
        t0 = self.clock()
        if self.mode == "mock":
            resp = self._serve_mock(req, sha)
        elif self.mode == "replay":
            resp = self._serve_cassette(sha)
        else:
            resp = self._cache_get(sha)
            if resp is None:
                rid = self._reserve(req, sha)
                try:
                    resp = self._live(req, sha)
                except BaseException:
                    if rid:
                        try:
                            self._release(rid)
                        except Exception:
                            pass    # the reserve stays open and counts as spent; keep the real error
                    raise
                resp.request_sha256, resp.usage = sha, norm_usage(resp.usage)
                resp.provider, resp.model = resp.provider or self.provider, resp.model or req.model
                cost = compute_cost(self.pricing, self.provider, req.model, resp.usage)
                resp.cost_usd = None if cost is None else float(cost)
                try:
                    self._ledger_append(resp, cost, rid)
                except Exception as e:
                    # The call is paid for: never lose the response or its audit record over the
                    # ledger. An unsettled reserve keeps counting against the budget (fail closed).
                    ledger = self._path(self.cfg.get("ledger"))
                    fix = (f"reserve {rid} stays open and counts against the budget; once the cost is "
                           f"known, run: python llm_client.py release {rid} --ledger {ledger} --apply"
                           if rid else "this call is missing from the ledger")
                    print(f"warning: could not write the ledger for request {sha[:12]} "
                          f"({e.__class__.__name__}: {e}); {fix}", file=sys.stderr)
                self._cache_put(sha, resp)
        resp.request_sha256 = sha
        resp.provider = resp.provider or self.provider
        resp.model = resp.model or req.model
        resp.usage = norm_usage(resp.usage)
        if resp.cost_usd is None:
            cost = compute_cost(self.pricing, self.provider, req.model, resp.usage)
            resp.cost_usd = None if cost is None else float(cost)
        if not resp.latency_ms:
            resp.latency_ms = int((self.clock() - t0) * 1000)
        self._audit(req, resp)
        return resp

    def _serve_mock(self, req: Request, sha: str) -> Response:
        if self.mock_responder:
            out = self.mock_responder(req, sha)
            return self._coerce(out)
        p = self._fixture("fixtures_dir", sha)
        if p.is_file():
            return self._coerce(json.loads(p.read_text(encoding="utf-8")))
        if self.cfg.get("mock_default") == "echo":
            last = req.messages[-1]["content"] if req.messages else ""
            return Response(text=f"[mock echo] {last if isinstance(last, str) else canonical(last)}",
                            stop_reason="end_turn")
        raise FixtureMiss(f"mock fixture missing: {p} (request_sha256={sha})")

    def _coerce(self, out: Any) -> Response:
        if isinstance(out, Response):
            return out
        if isinstance(out, str):
            return Response(text=out, stop_reason="end_turn")
        if isinstance(out, dict):
            if "raw" in out and len(out) == 1:
                return load_adapter(self.provider).parse_response(out["raw"])
            if "text" in out or "tool_calls" in out:
                return response_from_dict(out)
            return load_adapter(self.provider).parse_response(out)
        raise LLMError(f"mock responder returned {type(out).__name__}")

    def _serve_cassette(self, sha: str) -> Response:
        p = self._fixture("cassettes_dir", sha)
        if not p.is_file():
            raise FixtureMiss(f"replay miss: no cassette {p} (request_sha256={sha}); "
                              "re-record with --mode record")
        cas = json.loads(p.read_text(encoding="utf-8"))
        resp = load_adapter(cas.get("provider", self.provider)).parse_response(cas["response"]["body"])
        resp.latency_ms = int(cas.get("latency_ms") or 0)
        return resp

    def _cache_get(self, sha: str) -> Optional[Response]:
        d = self._path(self.cfg.get("cache_dir"))
        if not d or not (d / f"{sha}.json").is_file():
            return None
        r = response_from_dict(json.loads((d / f"{sha}.json").read_text(encoding="utf-8")))
        r.cost_usd = 0.0           # served locally: nothing billed
        return r

    def _cache_put(self, sha: str, resp: Response):
        d = self._path(self.cfg.get("cache_dir"))
        if d:
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{sha}.json").write_text(canonical(resp.to_dict()), encoding="utf-8")

    def _live(self, req: Request, sha: str) -> Response:
        adapter = load_adapter(self.provider)
        url, headers, body = adapter.build_request(req, self.cfg)
        payload = body if isinstance(body, (bytes, bytearray)) else canonical(body).encode("utf-8")
        if hasattr(adapter, "sign"):        # bedrock signs over the exact bytes sent
            headers = adapter.sign(url, headers, payload, self.cfg)
        rc, to = self.cfg["retry"], self.cfg["timeouts"]
        start = self.clock()
        attempts = int(rc["max_attempts"])
        last: Optional[LLMError] = None
        for attempt in range(attempts):
            t0 = self.clock()
            delay = None
            try:
                status, rh, data = self.transport("POST", url, headers, payload,
                                                  float(to["connect_s"]), float(to["read_s"]))
            except LLMError as e:
                last, status, rh = e, None, {}
                if not e.retryable:
                    raise
            else:
                if 200 <= status < 300:
                    try:
                        js = json.loads(data.decode("utf-8"))
                    except ValueError:
                        raise LLMError(f"{self.provider}: response was not JSON", status=status)
                    resp = adapter.parse_response(js)
                    resp.latency_ms = int((self.clock() - t0) * 1000)
                    if self.mode == "record":
                        self._save_cassette(sha, url, headers, body, status, js, resp.latency_ms)
                    return resp
                snippet = data[:300].decode("utf-8", "replace")
                last = LLMError(f"{self.provider}: HTTP {status}: {snippet}", status=status,
                                retryable=is_retryable_status(status))
                if not last.retryable:
                    raise last
                delay = retry_after_seconds(rh)
            if attempt + 1 >= attempts:
                break
            if delay is None:
                delay = backoff_delay(attempt, float(rc["base_delay_s"]), float(rc["max_delay_s"]),
                                      self.rng)
            delay = min(delay, float(rc["max_delay_s"]))
            if self.clock() - start + delay > float(rc["budget_s"]):
                raise LLMError(f"retry wall-clock budget {rc['budget_s']}s exhausted after "
                               f"{attempt + 1} attempt(s): {last}", status=last.status if last else None)
            self.sleep(delay)
        raise LLMError(f"gave up after {attempts} attempt(s): {last}",
                       status=last.status if last else None)

    def _save_cassette(self, sha, url, headers, body, status, js, latency_ms):
        d = self._path(self.cfg["cassettes_dir"])
        d.mkdir(parents=True, exist_ok=True)
        safe_headers = {k: v for k, v in headers.items() if not SECRET_HEADER.search(k)}
        u = urllib.parse.urlsplit(url)
        query = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(u.query)
                                        if not SECRET_HEADER.search(k)])
        cas = {"request_sha256": sha, "provider": self.provider, "recorded_at": _now(),
               "latency_ms": latency_ms,
               "request": {"url": urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, query, "")),
                           "headers": safe_headers, "body": body},
               "response": {"status": status, "body": js}}
        text = canonical(cas)
        if self.cassette_redact:
            text = self.cassette_redact(text)
            json.loads(text)       # a redact hook must keep the cassette valid JSON
        (d / f"{sha}.json").write_text(text, encoding="utf-8")

    def _audit(self, req: Request, resp: Response):
        if not self.audit:
            return
        md = req.metadata or {}
        event = {"actor": md.get("actor", "unknown"), "purpose": md.get("purpose", "unspecified"),
                 "provider": resp.provider, "model": resp.model, "mode": self.mode,
                 "params": {"max_tokens": req.max_tokens, "temperature": req.temperature},
                 "prompt_sha256": resp.request_sha256, "response_sha256": response_sha256(resp),
                 "redaction_profile": md.get("redaction_profile"),
                 "tokens": resp.usage, "cost": resp.cost_usd,
                 "tool_calls": [c.get("name") for c in resp.tool_calls],
                 "approval_ref": md.get("approval_ref"),
                 "prompt": canonical({"system": req.system, "messages": req.messages}),
                 "response": resp.text}
        if hasattr(self.audit, "append"):
            self.audit.append(event)
        else:
            self.audit(event)


def _ledger_rows(path: Path) -> List[dict]:
    if not path or not Path(path).is_file():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def ledger_total(path: Path) -> Decimal:
    """Exact sum of the known cost of every call in the ledger. Reserves are not spend."""
    total = Decimal(0)
    for row in _ledger_rows(path):
        if "kind" not in row:
            c = _usd(row.get("cost_usd"))
            if c is not None:
                total += c
    return total


def _reserve_state(rows: List[dict]):
    """({id: reserve row}, settled ids, released ids)."""
    reserves = {r.get("id"): r for r in rows if r.get("kind") == "reserve"}
    settled = {r.get("reserve_id") for r in rows if "kind" not in r and r.get("reserve_id") in reserves}
    released = {r.get("id") for r in rows if r.get("kind") == "release"}
    return reserves, settled, released


def open_reserves(path: Path) -> List[dict]:
    """Reserves neither settled nor released: calls in flight, or left by a process that died."""
    reserves, settled, released = _reserve_state(_ledger_rows(path))
    return [r for k, r in reserves.items() if k not in settled and k not in released]


def ledger_committed(path: Path) -> Decimal:
    """What the budget counts: the cost of every finished call plus every reserve still open.
    A budgeted call whose cost came back unknown keeps its reserve as its cost (fail closed);
    so does a reserve whose process died before settling or releasing it (see `release`)."""
    rows = _ledger_rows(path)
    reserves, settled, released = _reserve_state(rows)
    held = {k: _usd(r.get("reserve_usd")) or Decimal(0) for k, r in reserves.items()}
    spent = Decimal(0)
    for row in rows:
        if "kind" in row:
            continue
        rid, c = row.get("reserve_id"), _usd(row.get("cost_usd"))
        if c is not None:
            spent += c
        elif rid in held and rid not in released:
            spent += held[rid]
    return spent + sum((v for k, v in held.items() if k not in settled and k not in released), Decimal(0))


def ledger_lock(p: Path):
    """The holder lock that serialises budget reserves and settles on one ledger."""
    # Siblings load this file by path, so its folder may not be on sys.path yet.
    lib = str(resolve("holder-lock", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from holder_lock.lock import HolderLock
    return HolderLock(Path(p).with_name(Path(p).name + ".lock"))


def _write_line(p: Path, row: dict):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(canonical(row) + "\n")


def _age(ts: Any) -> str:
    try:
        t = dt.datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return "age unknown"
    return f"age {int((dt.datetime.now(dt.timezone.utc) - t).total_seconds())}s"


def release_reserve(path: Path, rid: str, apply: bool) -> str:
    """Close an open reserve. Raises ConfigError for an unknown, settled or released id."""
    def check():
        reserves, settled, released = _reserve_state(_ledger_rows(path))
        if rid not in reserves:
            raise ConfigError(f"no reserve {rid!r} in {path}")
        if rid in settled:
            raise ConfigError(f"reserve {rid} is already settled; nothing to release")
        if rid in released:
            raise ConfigError(f"reserve {rid} is already released")
        return reserves[rid]
    r = check()
    line = f"reserve {rid} ${_usd(r.get('reserve_usd')) or 0} ({_age(r.get('ts'))})"
    if not apply:
        return f"would release {line} (preview; add --apply)"
    with ledger_lock(path):
        check()                                   # re-check under the lock
        _write_line(Path(path), {"ts": _now(), "kind": "release", "id": rid})
    return f"released {line}"


# --------------------------------------------------------------------------------------- CLI
def _client_from_args(a) -> Client:
    cfg: dict = {}
    base = HERE
    if a.config:
        p = Path(a.config)
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError(f"cannot read config {p}: {e}")
        base = p.resolve().parent
    for k in ("mode", "model", "provider"):
        if getattr(a, k, None):
            cfg[k] = getattr(a, k)
    if getattr(a, "budget_usd", None) is not None:
        cfg["budget_usd"] = a.budget_usd
    return Client(cfg, base_dir=base)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Provider-neutral LLM call (stdlib only).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "hash"):
        s = sub.add_parser(name)
        s.add_argument("prompt")
        s.add_argument("--config")
        s.add_argument("--model")
        s.add_argument("--provider")
        s.add_argument("--mode", choices=["live", "mock", "record", "replay"])
        s.add_argument("--system")
        s.add_argument("--max-tokens", type=int, default=1024)
        s.add_argument("--budget-usd", type=float)
        s.add_argument("--json", action="store_true")
    m = sub.add_parser("models")
    m.add_argument("--config")
    m.add_argument("--pricing")
    c = sub.add_parser("cost")
    c.add_argument("--ledger", required=True)
    r = sub.add_parser("release")
    r.add_argument("reserve_id")
    r.add_argument("--ledger", required=True)
    r.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "cost":
            ledger = Path(a.ledger)
            print(f"ledger total: ${ledger_total(ledger):.6f}")
            held = open_reserves(ledger)
            total = sum((_usd(x.get("reserve_usd")) or Decimal(0) for x in held), Decimal(0))
            print(f"open reserves: ${total:.6f} ({len(held)})")
            for x in held:
                print(f"  {x.get('id')}  ${_usd(x.get('reserve_usd')) or 0}  {_age(x.get('ts'))}")
            return 0
        if a.cmd == "release":
            print(release_reserve(Path(a.ledger), a.reserve_id, a.apply))
            return 0
        if a.cmd == "models":
            cfg = {}
            if a.config:
                cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
            pr = load_pricing(Path(a.pricing) if a.pricing else HERE / "pricing.example.json")
            print(f"default: {cfg.get('provider', DEFAULTS['provider'])}/{cfg.get('model', DEFAULTS['model'])}")
            print(f"providers: {', '.join(sorted(PROVIDERS))}")
            for k, row in sorted(pr.items()):
                priced = _price(row.get("input")) is not None and _price(row.get("output")) is not None
                print(f"  {k:<45} {'priced' if priced else 'UNPRICED (placeholder)'}")
            return 0
        client = _client_from_args(a)
        req = Request(model=a.model or client.cfg["model"],
                      messages=[{"role": "user", "content": a.prompt}],
                      system=a.system, max_tokens=a.max_tokens,
                      metadata={"actor": os.environ.get("LLM_ACTOR", "cli"), "purpose": "cli-ask"})
        if a.cmd == "hash":
            print(request_sha256(req, client.provider))
            return 0
        resp = client.call(req)
        if a.json:
            d = resp.to_dict()
            d.pop("raw", None)
            print(json.dumps(d, indent=2))
        else:
            print(resp.text)
            cost = "unpriced" if resp.cost_usd is None else f"${resp.cost_usd:.6f}"
            print(f"[{resp.provider}/{resp.model} {resp.usage['input_tokens']}in/"
                  f"{resp.usage['output_tokens']}out {cost} {resp.latency_ms}ms]", file=sys.stderr)
        return 0
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except TimeoutError as e:
        print(f"ledger lock: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"bad input (corrupt ledger or JSON file?): {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
