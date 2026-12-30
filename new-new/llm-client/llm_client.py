#!/usr/bin/env python3
"""llm_client.py - one provider-neutral LLM call, with retries, local cost, a budget and replayable tests.

Answers "can I call a model from a locked-down box with nothing but the standard library, and prove
afterwards what was sent, what it cost and that the tests never touched the network?".

One Request shape in, one Response shape out. Provider specifics live in vendor adapters
(anthropic/, bedrock/, azure-openai/, vertex/, openai-compatible/, ollama/), each a file with
build_request(Request, cfg) -> (url, headers, body) and parse_response(json) -> Response.

This module keeps the wire. Prices and cost come from the pricing lib, the budget ledger from
spend, the privacy decision from outbound-privacy, and prompt-cache outcomes (Client.runner) from
promptcache, all found by name.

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
               live and record modes need a "privacy" key: a redaction policy, or an explicit
               opt-out with an approval_ref.
    pricing    a pricing-lib price table (pricing.example.json); a model absent from it is unpriced.

Outputs:
    stdout     the response text (or the Response as JSON with --json)
    ledger     JSONL, one line per billable (live/record) call, cost as a decimal string; `cost` sums
               it. With a budget, reserve/release lines hold the budget for calls in flight.
    cassettes  record mode only; request/response pairs with no credentials

Exit codes: 0 ok, 1 call failed / budget refused / replay or mock miss, 2 bad input or config
            (including a missing required module).
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import email.utils
import hashlib
import http.client
import importlib
import importlib.util
import json
import math
import os
import random
import re
import sys
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from importlib.machinery import SourceFileLoader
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
MAX_BODY = 8 * 1024 * 1024        # a larger response is refused, not buffered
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
    "privacy": None,
}
SENDING_MODES = ("live", "record")
# Under a privacy policy every part of the outgoing request is either redacted or refused. Each content
# block type that can be redacted names the keys it may carry: identifiers (checked, never rewritten),
# content (every leaf redacted) and nested blocks.
BLOCK_KEYS = {
    "text": {"ids": (), "leaves": ("text", "citations"), "blocks": ()},
    "tool_use": {"ids": ("id", "name"), "leaves": ("input",), "blocks": ()},
    "tool_result": {"ids": ("tool_use_id",), "leaves": (), "blocks": ("content",)},
    "document": {"ids": (), "leaves": ("title", "context", "citations"), "blocks": ()},
    "search_result": {"ids": (), "leaves": ("source", "title", "citations"), "blocks": ("content",)},
}
MESSAGE_ROLES = ("user", "assistant")
DOCUMENT_TEXT_TYPES = ("text/plain",)
CACHE_CONTROL_KEYS = frozenset({"type", "ttl"})
TOOL_IDS = ("name", "type")            # a tool's identifiers; every other leaf is redacted
TOOL_LOCAL_KEYS = ("effect", "handler")  # kit-side tool fields the adapters never send
PRIVACY_FIELDS = frozenset({"messages", "system", "tools"})  # extra keys that would replace them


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
    retry: Optional[Dict[str, Any]] = None   # per-call overrides of the config: max_attempts, read_s. Not hashed.


@dataclass
class Response:
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    stop_reason: Optional[str] = None
    usage: Dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    cost_usd: Optional[float] = None       # float for callers; the ledger keeps the exact decimal
    latency_ms: int = 0
    retries: int = 0                       # attempts beyond the first that this call needed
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


def number_text(n) -> str:
    """A number's digits as json.dumps writes them, without the sign (int.__repr__ / float.__repr__,
    so a subclass's __str__ cannot change them)."""
    return int.__repr__(abs(int(n))) if isinstance(n, int) else float.__repr__(abs(float(n)))


def response_sha256(resp: Response) -> str:
    return sha256_text(canonical({"text": resp.text, "tool_calls": resp.tool_calls}))


CACHE_USAGE = ("cache_read", "cache_write", "cache_write_1h")


def norm_usage(u: Optional[dict]) -> Dict[str, int]:
    """Token counts as ints. A cache count is kept only when the provider reported it: an absent
    `cache_read` means "not reported", which promptcache must not read as a miss. `cache_write`
    counts every cache write; `cache_write_1h` is the 1-hour part of it."""
    u = u or {}
    out = {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens")}
    out.update({k: int(u[k]) for k in CACHE_USAGE if u.get(k) is not None})
    return out


def _reject_constant(name):
    raise ValueError(f"non-JSON constant {name}")


def _finite_float(text):
    # parse_constant only catches the literals NaN and Infinity; "1e999" parses to inf.
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number out of range")
    return value


def read_json(data: bytes) -> Any:
    """A provider reply's JSON. NaN, Infinity and numbers too large for a float are not JSON, and a
    token count read from one would reach the ledger and the price arithmetic, so each is an error."""
    return json.loads(data.decode("utf-8"), parse_constant=_reject_constant, parse_float=_finite_float)


def read_key(env: str, who: str) -> str:
    """The API key held in environment variable `env`, for an adapter's header. It goes into an HTTP
    header, so anything outside printable ASCII (a stray newline, a pasted non-ASCII character) would
    split the header or be refused by http.client: that is a config error, and the message names the
    variable, never the value."""
    key = (os.environ.get(env) or "").strip()
    if not key:
        raise ConfigError(f"{who}: env var {env} is not set")
    if any(not "!" <= ch <= "~" for ch in key):
        raise ConfigError(f"{who}: env var {env} holds whitespace or non-ASCII characters; an API key "
                          "is printable ASCII")
    return key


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
    mod.read_key = read_key
    mod.LLMError = LLMError
    mod.ConfigError = ConfigError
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


def parse_reply(provider: str, js: Any, cfg: dict) -> Response:
    """A provider's JSON reply as a Response. The openai-compatible adapter reads where the provider
    reports cache hits from the config (its `preset`, or `cache_hit_path`), so it is given the config."""
    adapter = load_adapter(provider)
    if getattr(adapter, "READS_CONFIG", False):
        return adapter.parse_response(js, cfg=cfg)
    return adapter.parse_response(js)


def concurrency_cap(provider: str, model: str) -> int:
    """The account-level concurrency cap a preset's provider publishes for `model`, so a caller can
    size its fan-out. llm-client does not rate-limit itself. Caps change: check the provider's docs."""
    presets = load_adapter("openai-compatible").PRESETS
    if provider not in presets:
        raise ConfigError(f"no concurrency cap for {provider!r}; presets: {', '.join(sorted(presets))}")
    preset = presets[provider]
    return preset["concurrency"].get(model, preset["default_concurrency"])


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


_LIBS: Dict[str, Any] = {}


def _lib(name: str):
    """A required lib that is a package (pricing, spend, promptcache), found by name and imported
    on first use. One the registry does not name raises LookupError; one that cannot be imported,
    or that raises anything while importing, raises ConfigError and is not cached, so a later call
    tries again. `main` reports both as exit 2."""
    if name not in _LIBS:
        folder = Path(resolve(name, start=HERE))
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        before = set(sys.modules)
        try:
            _LIBS[name] = importlib.import_module(name)
        except Exception as e:          # ImportError, a SyntaxError, or anything the lib raises importing
            for key in set(sys.modules) - before:       # no half-built package or submodule is kept
                if key == name or key.startswith(name + "."):
                    del sys.modules[key]
            raise ConfigError(f"required module {name!r} in {folder} could not be imported: "
                              f"{type(e).__name__}: {e}")
    return _LIBS[name]


_FILE_LIBS_LOCK = threading.RLock()     # one execution of a file at a time: Clients built together share one Gate
_FILE_LIBS: Dict[tuple, Any] = {}       # (resolved file, sha256 of its bytes) -> the module made from it


def _lib_file(name: str, export: str):
    """A required lib that is one file (outbound-privacy), as the module object of the file this
    module's registry names for it. Every call looks the file up and reads it; only executing it
    is kept, per resolved file and content, so that every Client built on one file holds the same
    classes (one `Gate`: isinstance holds across Clients). A file that has
    changed is executed again. The module is never taken by its bare name: a module some other
    code imported as `export` is used only if it was imported from this same file as it is now.

    A lib the registry does not name raises LookupError; a file that is missing, unreadable or
    fails while it executes raises ConfigError, and nothing of the failure is kept. `main` reports
    both as exit 2."""
    path = Path(resolve(name, export, start=HERE))
    if not path.is_file():
        raise ConfigError(f"required module {name!r}: module file not found: {path}")
    try:
        source = path.read_bytes()
        real = str(path.resolve())
    except OSError as e:
        raise ConfigError(f"required module {name!r}: cannot read module file {path}: {e}")
    key = (real, hashlib.sha256(source).hexdigest())
    with _FILE_LIBS_LOCK:
        if key not in _FILE_LIBS:
            mod = _imported_from(export, *key)
            if mod is None:
                # Loaded under the registered path, so the loader sees its .py name even when it is a link.
                alias = f"{export}_{hashlib.sha256(chr(0).join(key).encode('utf-8')).hexdigest()[:16]}"
                spec = importlib.util.spec_from_file_location(alias, str(path),
                                                              loader=SourceFileLoader(alias, str(path)))
                mod = importlib.util.module_from_spec(spec)
                sys.modules[alias] = mod    # its dataclasses look the module up by name
                try:                        # the bytes read above, so the key names what was executed
                    exec(spec.loader.source_to_code(source, str(path)), mod.__dict__)
                except BaseException as e:  # a SyntaxError, or anything the lib raises importing
                    sys.modules.pop(alias, None)        # no half-built module is left, whatever ended it
                    if not isinstance(e, Exception):
                        raise                           # SystemExit, KeyboardInterrupt: not a config error
                    raise ConfigError(f"required module {name!r} in {path} could not be imported: "
                                      f"{type(e).__name__}: {e}")
            _FILE_LIBS[key] = mod
    return _FILE_LIBS[key]


def _imported_from(export: str, real: str, digest: str):
    """The module other code imported as `export`, if its import spec says it came from the source
    file `real` and it recorded, as SOURCE_SHA256, the content that file has now; else None."""
    mod = sys.modules.get(export)
    spec = getattr(mod, "__spec__", None)
    origin = getattr(spec, "origin", None)
    if not origin or not isinstance(getattr(spec, "loader", None), SourceFileLoader):
        return None
    try:
        same = str(Path(origin).resolve()) == real
    except OSError:
        return None
    return mod if same and getattr(mod, "SOURCE_SHA256", None) == digest else None


# Keys of the price table llm-client read before the pricing lib owned it. No reader is kept.
OLD_PRICE_TABLE = {
    "per_million_tokens": 'the table is now pricing\'s format: top-level "<provider>/<model>" entries',
    "cache_read": 'the cache-read rate is now "cached_input"',
}
PRICE_TABLE_SHAPE = ('{"<provider>/<model>": {"input": "2.00", "cached_input": "0.20", "output": "10.00", '
                     '"cache_write": "2.50", "source": "<pricing page URL>", "read": "YYYY-MM-DD"}}')


def _refuse_old_price_table(table: Any, where: str):
    if not isinstance(table, dict):
        raise ConfigError(f"{where}: a price table is a JSON object; expected {PRICE_TABLE_SHAPE}")
    entries = [v for k, v in table.items() if not str(k).startswith("_") and isinstance(v, dict)]
    for key, now in OLD_PRICE_TABLE.items():
        if key in table or any(key in e for e in entries):
            raise ConfigError(f"{where}: {key!r} is llm-client's old price table shape; {now}. Each entry "
                              f"needs cached_input and the source/read of its prices: {PRICE_TABLE_SHAPE}")


def load_price_table(spec: Any, base: Path, required: bool = False) -> dict:
    """The pricing-lib table named by the config's `pricing`: a path (relative to the config's
    folder) or the table itself. A missing file is an empty table (every model unpriced), unless
    `required`, which is when the caller's own config named it: then it is a ConfigError."""
    pricing = _lib("pricing").cost
    if spec is None:
        return {}
    if isinstance(spec, dict):
        _refuse_old_price_table(spec, "pricing")
        errors = pricing.validate_table(spec)
        if errors:
            raise ConfigError("pricing: " + "; ".join(errors))
        return {k: v for k, v in spec.items() if not str(k).startswith("_")}
    if not isinstance(spec, str) or not spec:
        raise ConfigError(f"pricing must be a path or a price table, got {spec!r}")
    path = Path(spec) if Path(spec).is_absolute() else base / spec
    if not path.is_file():
        if required:
            raise ConfigError(f"pricing: price table {path} does not exist (named by the config)")
        return {}
    try:
        _refuse_old_price_table(json.loads(path.read_text(encoding="utf-8")), str(path))
        return pricing.load_prices(str(path))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot use price table {path}: {e}")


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
            data = r.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:      # one byte over tells a full-size body from an oversized one
                raise LLMError(f"response too large (over {MAX_BODY} bytes)")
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


def _own_copy(value: Any) -> Any:
    """A copy of a config value that shares no dict or list with the caller's, at any depth.
    Other objects are kept as given."""
    if isinstance(value, dict):
        return {k: _own_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_own_copy(v) for v in value]
    return value


class Client:
    def __init__(self, config: Optional[dict] = None, *, base_dir: Optional[Path] = None,
                 transport: Optional[Callable] = None, mock_responder: Optional[Callable] = None,
                 pre_send: Optional[Callable] = None, audit: Any = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 rng: Optional[random.Random] = None, write_guard: Optional[Callable[[str], object]] = None):
        """`write_guard`, when given, is called with each path llm-client is about to write (ledger,
        cassettes, exact cache, a runner's cache ledger) and raises to refuse it; llmkit passes
        `fsio.assert_write_allowed`.

        The Client keeps its own copy of the "privacy" value (see `_own_copy`), so a caller who
        later changes its dict changes nothing this Client, or a copy of it, decides."""
        cfg = json.loads(json.dumps(DEFAULTS))
        for k, v in (config or {}).items():
            if k == "privacy":
                v = _own_copy(v)            # __setstate__ decides again from it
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
        self.write_guard = write_guard
        self.privacy = self._load_privacy(cfg.get("privacy"))
        self.pre_send = pre_send or load_hook(cfg.get("pre_send"), self.base)
        self.cassette_redact = load_hook(cfg.get("cassette_redact"), self.base)
        self.audit = audit if audit is not None else self._load_audit(cfg.get("audit"))
        # A table the caller's config names is enforced: a missing file is an error, and runners must be
        # able to price their model (an empty table prices nothing). No `pricing` key means no check.
        self.prices_configured = (config or {}).get("pricing") is not None
        self.prices = load_price_table(cfg["pricing"], self.base, required=self.prices_configured)
        self.spend = self._load_budget(cfg.get("budget_usd"))

    def __getstate__(self):
        """A pickled Client carries its configuration, not its privacy decision: a Gate holds a
        policy and a redact module that belong to this process and this kit."""
        state = dict(self.__dict__)
        del state["privacy"]
        return state

    def __setstate__(self, state):
        """The privacy decision is made again where the Client is unpickled, from the
        restored config's "privacy" value. A kit that is broken in that process refuses as a first
        construction does."""
        self.__dict__.update(state)
        self.privacy = self._load_privacy(self.cfg.get("privacy"))

    def __copy__(self):
        """A shallow copy shares everything, the privacy decision included, and reads no files."""
        new = type(self).__new__(type(self))
        new.__dict__.update(self.__dict__)
        return new

    def __deepcopy__(self, memo):
        """A deep copy of everything but the privacy decision, which it shares (a Gate is frozen):
        it reads no files, so it holds the decision the original holds."""
        import copy
        new = type(self).__new__(type(self))
        memo[id(self)] = new
        state = {k: v for k, v in self.__dict__.items() if k != "privacy"}
        new.__dict__.update(copy.deepcopy(state, memo))
        new.privacy = self.privacy
        return new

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

    def _load_privacy(self, spec):
        """The privacy decision a sending mode needs, as an outbound-privacy Gate: a redaction policy
        for destination "llm", or an explicit opt-out ({"policy": null}). Either way an approval_ref,
        recorded on every audit event. mock and replay send nothing, so they need none (None)."""
        sends = self.mode in SENDING_MODES
        if spec is None and not sends:
            return None           # what load would return; a mock run does not need the lib found
        op = _lib_file("outbound-privacy", "outbound_privacy")
        try:      # redact comes from llm-client's own registry, as when llm-client loaded it itself
            return op.load(spec, sends=sends, base_dir=self.base, who=f"mode {self.mode}",
                           resolver=lambda name, export: resolve(name, export, start=HERE))
        except op.PrivacyConfigError as e:
            raise ConfigError(str(e))

    def _load_budget(self, budget):
        """spend's ledger budget when `budget_usd` is set and the mode bills; None otherwise."""
        if budget is None or self.mode not in SENDING_MODES:
            return None
        p = self._path(self.cfg.get("ledger"))
        if not p:
            raise ConfigError("budget_usd is set but no ledger is configured; the budget is kept in "
                              "the ledger, so refusing (set \"ledger\")")
        try:
            return _lib("spend").ledger.LedgerSpend(p, str(budget))
        except (TypeError, ValueError, ArithmeticError):
            raise ConfigError(f"budget_usd must be a non-negative number, got {budget!r}")

    def _check_writes(self, sha: str):
        """Put every path a billed call will write past `write_guard` before anything is sent, so a
        refused path stops the call rather than losing a paid response."""
        if self.write_guard is None:
            return
        paths = [self._path(self.cfg.get("ledger")), self._path(self.cfg.get("cache_dir"))]
        if paths[1]:
            paths[1] = paths[1] / f"{sha}.json"
        if self.mode == "record":
            paths.append(self._path(self.cfg["cassettes_dir"]) / f"{sha}.json")
        for p in paths:
            if p:
                self.write_guard(str(p))

    def _price(self, model: str) -> Optional[dict]:
        return self.prices.get(f"{self.provider}/{model}") or self.prices.get(model)

    def _cost(self, model: str, usage: Dict[str, int]) -> Optional[str]:
        """pricing's decimal string for one call, or None when the model or a token kind is unpriced."""
        price = self._price(model)
        return None if price is None else _lib("pricing").cost.cost(usage, price)

    def _reserve(self, req: Request, sha: str) -> Optional[str]:
        """With a budget, hold the request's estimated maximum cost in spend's ledger before sending.
        Returns the reserve id to settle or release, or None when no budget applies."""
        if self.spend is None:
            return None
        ledger = _lib("spend").ledger
        prompt = len(canonical({"system": req.system, "messages": req.messages, "tools": req.tools}).encode("utf-8"))
        wants_cache = "cache_control" in canonical([req.system, req.messages, req.tools, req.extra])
        try:
            est = ledger.budget_estimate(self._price(req.model), prompt_bytes=prompt,
                                         max_tokens=int(req.max_tokens), cache=wants_cache)
            return self.spend.reserve(est, request_sha256=sha)
        except ledger.BudgetRefused as e:
            raise BudgetExceeded(f"{self.provider}/{req.model}: {e}") from e
        except ledger.UnreadableLedger as e:
            raise BudgetExceeded(f"budget ledger {self.spend.path}: {e}") from e

    def _ledger_append(self, resp: Response, cost: Optional[str], rid: Optional[str]):
        p = self._path(self.cfg.get("ledger"))
        if not p:
            return
        row = {"ts": _now(), "request_sha256": resp.request_sha256, "provider": resp.provider,
               "model": resp.model, "usage": resp.usage, "cost_usd": cost}
        if rid is not None:
            self.spend.settle(rid, row)
            return
        ledger = _lib("spend").ledger
        with ledger.ledger_lock(p):
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write(canonical(row) + "\n")

    def _fixture(self, folder_key: str, sha: str) -> Path:
        return self._path(self.cfg[folder_key]) / f"{sha}.json"

    # ---- the call
    def call(self, req: Request) -> Response:
        if not req.model:
            req.model = self.cfg["model"]
        if self.privacy:
            req = self._privacy_pre_send(req)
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
                self._check_writes(sha)
                rid = self._reserve(req, sha)
                try:
                    resp = self._live(req, sha)
                except BaseException:
                    if rid:
                        try:
                            self.spend.release(rid)
                        except Exception:
                            pass    # the reserve stays open and counts as spent; keep the real error
                    raise
                resp.request_sha256, resp.usage = sha, norm_usage(resp.usage)
                resp.provider, resp.model = resp.provider or self.provider, resp.model or req.model
                cost = self._cost(req.model, resp.usage)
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
            cost = self._cost(req.model, resp.usage)
            resp.cost_usd = None if cost is None else float(cost)
        if not resp.latency_ms:
            resp.latency_ms = int((self.clock() - t0) * 1000)
        self._audit(req, resp)
        return resp

    def _privacy_pre_send(self, req: Request) -> Request:
        """The built-in pre-send step, before any user hook. Unless the config opted out, the whole
        outgoing request fails closed: every leaf of `system`, `messages`, `tools` and `extra` is
        rewritten with redact's rule for destination llm, or the call is refused with ConfigError.
        Strings are redacted; a number whose digits the detectors match becomes the redacted string;
        identifiers (tool and tool_use names and ids, dict keys) that the detectors match, block
        types or keys outside BLOCK_KEYS, unknown message roles and keys, non-JSON leaves and an
        `extra` that sets messages, system or tools are refused. The approval_ref, the per-label
        counts and the policy's identity go in the metadata for the audit event. The caller's
        Request is not changed."""
        gate = self.privacy
        md = dict(req.metadata or {}, approval_ref=gate.approval_ref)
        if gate.policy is None:
            return dataclasses.replace(req, metadata=md)
        overrides = sorted(PRIVACY_FIELDS.intersection(req.extra or {}))
        if overrides:
            raise ConfigError(f"privacy: Request.extra sets {', '.join(overrides)}, which the adapter would "
                              "send in place of the redacted fields; refusing")
        counts: Dict[str, int] = {}

        def refuse(why):
            raise ConfigError(f"privacy: {why}; refusing rather than sending it unredacted")

        def clean(text: str) -> str:
            out, found = gate.redact_counts(text)
            for label, n in found.items():
                counts[label] = counts.get(label, 0) + n
            return out

        def ident(value, where):
            """An identifier is sent as it is, so one the policy would rewrite cannot be sent."""
            if not isinstance(value, str):
                refuse(f"{where} must be a string, got {type(value).__name__}")
            # Also with hyphens as spaces: the detectors skip digits right after a "-" (so a negative
            # or a hyphenated id is not a card), and an identifier is refused, never rewritten, so
            # erring strict costs nothing.
            if any(gate.changes(v) for v in (value, value.replace("-", " "))):
                refuse(f"{where} holds data the policy redacts, and an identifier cannot be rewritten")
            return value

        def leaves(value, where):
            if isinstance(value, str):
                return clean(value)
            if value is None or isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                # The digits as json.dumps sends them, unsigned: a sign hides a card from the
                # detectors' lookbehind, and an int subclass can override __str__.
                text = number_text(value)
                out = clean(text)
                return value if out == text else out
            if isinstance(value, (list, tuple)):
                return [leaves(v, where) for v in value]
            if isinstance(value, dict):
                return {ident(k, f"a key in {where}"): leaves(v, where) for k, v in value.items()}
            refuse(f"{where} holds a {type(value).__name__}, which cannot be redacted")

        def cache_control(value, where):
            if not isinstance(value, dict) or set(value) - CACHE_CONTROL_KEYS:
                refuse(f"{where}.cache_control may only hold {', '.join(sorted(CACHE_CONTROL_KEYS))}")
            return {k: ident(v, f"{where}.cache_control.{k}") for k, v in value.items()}

        def content(value, where):
            if isinstance(value, str):
                return clean(value)
            if isinstance(value, list):
                return [block(b, where) for b in value]
            if value is None:
                return value
            refuse(f"{where} is a {type(value).__name__}, not text or content blocks")

        def block(b, where):
            kind = b.get("type") if isinstance(b, dict) else None
            spec = BLOCK_KEYS.get(kind)
            if spec is None:
                refuse(f"cannot redact a {kind or type(b).__name__!s} content block in {where}; only "
                       f"{', '.join(sorted(BLOCK_KEYS))} can be sent under a policy")
            where = f"{where} {kind} block"
            out = {"type": kind}
            for k, v in b.items():
                if k == "type":
                    continue
                if k in spec["ids"]:
                    out[k] = ident(v, f"{where} {k}")
                elif k in spec["leaves"]:
                    out[k] = leaves(v, f"{where} {k}")
                elif k in spec["blocks"]:
                    out[k] = content(v, f"{where} {k}")
                elif k == "cache_control":
                    out[k] = cache_control(v, where)
                elif k == "is_error" and kind == "tool_result" and isinstance(v, bool):
                    out[k] = v
                elif k == "source" and kind == "document":
                    out[k] = document_source(v, where)
                else:
                    refuse(f"unexpected key {k!r} in a {where}")
            return out

        def document_source(src, where):
            kind = src.get("type") if isinstance(src, dict) else None
            if kind == "text":
                if set(src) - {"type", "media_type", "data"}:
                    refuse(f"unexpected keys in a {where} text source")
                if src.get("media_type", "text/plain") not in DOCUMENT_TEXT_TYPES:
                    refuse(f"a {where} text source must have media_type {', '.join(DOCUMENT_TEXT_TYPES)}")
                return dict(src, data=leaves(src.get("data"), where))
            if kind == "content":
                if set(src) - {"type", "content"}:
                    refuse(f"unexpected keys in a {where} content source")
                return {"type": "content", "content": content(src.get("content"), where)}
            refuse(f"cannot redact a document with a {kind!r} source; send its text instead")

        def message(m, i):
            where = f"messages[{i}]"
            if not isinstance(m, dict):
                refuse(f"{where} is a {type(m).__name__}, not a message object")
            if set(m) - {"role", "content"}:
                refuse(f"{where} has keys other than role and content: {', '.join(sorted(set(m) - {'role', 'content'}))}")
            if m.get("role") not in MESSAGE_ROLES:
                refuse(f"{where} role must be one of {', '.join(MESSAGE_ROLES)}")
            return {"role": m["role"], "content": content(m.get("content"), where)}

        def tool(t, i):
            where = f"tools[{i}]"
            if not isinstance(t, dict):
                refuse(f"{where} is a {type(t).__name__}, not a tool object")
            return {ident(k, f"a key in {where}"): v if k in TOOL_LOCAL_KEYS else
                    ident(v, f"{where} {k}") if k in TOOL_IDS else
                    leaves(v, f"{where} {k}") for k, v in t.items()}

        ident(req.model, "model")
        if type(req.max_tokens) is not int:
            refuse(f"max_tokens must be an int, got {type(req.max_tokens).__name__}")
        if req.temperature is not None and type(req.temperature) not in (int, float):
            refuse(f"temperature must be a number, got {type(req.temperature).__name__}")
        for name, n in (("max_tokens", req.max_tokens), ("temperature", req.temperature)):
            if n is not None and gate.changes(number_text(n)):
                refuse(f"{name} holds data the policy redacts")

        system = content(req.system, "system")
        messages = [message(m, i) for i, m in enumerate(req.messages or [])]
        tools = None if req.tools is None else [tool(t, i) for i, t in enumerate(req.tools)]
        extra = None if req.extra is None else {ident(k, "a Request.extra key"): leaves(v, f"Request.extra {k}")
                                                for k, v in req.extra.items()}
        md["redaction_counts"] = counts
        md["redaction_profile"] = gate.profile()
        return dataclasses.replace(req, system=system, messages=messages, tools=tools, extra=extra, metadata=md)

    def runner(self, model: Optional[str] = None, *, system: Any = None, max_tokens: int = 1024,
               cache_ledger: Optional[str] = None, stop_on_prefix_change: bool = True,
               temperature: Optional[float] = None, response_format: Optional[dict] = None,
               extra: Optional[dict] = None, timeout: Optional[float] = None,
               max_retries: Optional[int] = None) -> Callable[..., str]:
        """A prompt -> reply-text callable for llmkit-style callers: `runner(prompt, label="")`.
        Each runner owns one promptcache PrefixTracker, which names every call's cache outcome and,
        with `cache_ledger`, appends it there with the call's label, provider, model, token counts,
        retries, seconds and, when the model is priced, `cost_usd`. Errors are LLMError, including a
        changed prefix, which stops the run unless `stop_on_prefix_change=False`: use one runner per
        stable prefix.

        `temperature`, `response_format` and `extra` go into every request body; `timeout` is the read
        timeout in seconds and `max_retries` the retries after the first attempt, each replacing the
        config's value for this runner. When the config names a price table and `model` is not in
        it, this raises ConfigError now, before any request is paid for."""
        model = model or self.cfg["model"]
        if self.prices_configured and self._price(model) is None:
            raise ConfigError(f"no price for model {model!r} in the price table; add it, or the runner "
                              "cannot record cost")
        merged = dict(extra or {})
        if response_format is not None:
            merged["response_format"] = response_format
        retry = {}
        if max_retries is not None:
            retry["max_attempts"] = int(max_retries) + 1
        if timeout is not None:
            retry["read_s"] = float(timeout)
        prefix = _lib("promptcache").prefix
        ledger = self._path(cache_ledger) if cache_ledger else None
        tracker = prefix.PrefixTracker(ledger_path=str(ledger) if ledger else None,
                                       stop_on_prefix_change=stop_on_prefix_change, guard=self.write_guard)

        def run(prompt: str, *, label: str = "") -> str:
            resp = self.call(Request(model, [{"role": "user", "content": prompt}], system,
                                     max_tokens=max_tokens, temperature=temperature,
                                     metadata={"label": label}, extra=dict(merged) or None,
                                     retry=dict(retry) or None))
            seen = {"label": label, "provider": resp.provider or self.provider, "model": resp.model or model,
                    "prompt_tokens": resp.usage.get("input_tokens", 0) + resp.usage.get("cache_read", 0),
                    "completion_tokens": resp.usage.get("output_tokens", 0),
                    "retries": resp.retries, "seconds": round(resp.latency_ms / 1000, 2)}
            cost = self._cost(model, resp.usage) if self.prices_configured else None
            if cost is not None:
                seen["cost_usd"] = cost
            try:
                tracker.observe(prompt, resp.usage, extra=seen)
            except prefix.PrefixChanged as e:
                raise LLMError(str(e)) from e
            return resp.text
        run.tracker = tracker
        return run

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
                return parse_reply(self.provider, out["raw"], self.cfg)
            if "text" in out or "tool_calls" in out:
                return response_from_dict(out)
            return parse_reply(self.provider, out, self.cfg)
        raise LLMError(f"mock responder returned {type(out).__name__}")

    def _serve_cassette(self, sha: str) -> Response:
        p = self._fixture("cassettes_dir", sha)
        if not p.is_file():
            raise FixtureMiss(f"replay miss: no cassette {p} (request_sha256={sha}); "
                              "re-record with --mode record")
        cas = json.loads(p.read_text(encoding="utf-8"))
        resp = parse_reply(cas.get("provider", self.provider), cas["response"]["body"], self.cfg)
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
        self._wire_scan(url, body)
        payload = body if isinstance(body, (bytes, bytearray)) else canonical(body).encode("utf-8")
        if hasattr(adapter, "sign"):        # bedrock signs over the exact bytes sent
            headers = adapter.sign(url, headers, payload, self.cfg)
        rc, to = dict(self.cfg["retry"]), dict(self.cfg["timeouts"])
        rc["max_attempts"] = (req.retry or {}).get("max_attempts", rc["max_attempts"])
        to["read_s"] = (req.retry or {}).get("read_s", to["read_s"])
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
                        js = read_json(data)
                    except (ValueError, RecursionError):
                        raise LLMError(f"{self.provider}: response was not JSON", status=status)
                    resp = parse_reply(self.provider, js, self.cfg)
                    resp.latency_ms = int((self.clock() - t0) * 1000)
                    resp.retries = attempt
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

    def _wire_scan(self, url: str, body: Any):
        """Under a privacy policy, the last check before anything is sent: the policy's detectors over
        the request-derived part of the URL and every string, number and key of the body the adapter
        built. An adapter can join separately redacted pieces back into something the policy redacts
        (Chat Completions joins text blocks with ""); any match, or a value of a type the scan cannot
        read, refuses the call."""
        gate = self.privacy
        if gate is None or gate.policy is None:
            return
        if isinstance(body, (bytes, bytearray)):
            try:
                body = json.loads(bytes(body).decode("utf-8"))
            except ValueError:
                body = bytes(body).decode("utf-8", "replace")

        def check(text: str, where: str):
            if gate.changes(text):
                raise ConfigError(f"privacy: the {self.provider} request body would send data the policy "
                                  f"redacts at {where} (the adapter put redacted pieces back together); "
                                  "refusing, nothing was sent")

        def walk(v, where):
            if isinstance(v, str):
                check(v, where)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                check(number_text(v), where)
            elif isinstance(v, dict):
                for k, x in v.items():
                    check(str(k), f"a key in {where}")
                    walk(x, f"{where}.{k}")
            elif isinstance(v, (list, tuple)):
                for i, x in enumerate(v):
                    walk(x, f"{where}[{i}]")
            elif v is not None and not isinstance(v, bool):
                # canonical() would send it as str(v); refuse rather than guess what that holds.
                raise ConfigError(f"privacy: the {self.provider} request body holds a "
                                  f"{type(v).__name__} at {where}, which the privacy scan cannot read; "
                                  "refusing, nothing was sent")
        rest = self._url_request_part(url)
        if gate.changes(rest):
            raise ConfigError(f"privacy: the {self.provider} request URL would send data the policy redacts "
                              "in the part the request decides (the model or deployment segment); "
                              "refusing, nothing was sent")
        walk(body, "body")

    def _url_request_part(self, url: str) -> str:
        """The part of url that comes from the request, for the wire scan. The scheme, host and the
        configured base_url/endpoint are config, not request data: an IP-addressed self-hosted endpoint
        (ollama at http://192.168.1.20:11434) must not trip the IPV4 detector. With a configured prefix
        the rest of the URL is returned; otherwise (adapter-default hosts, vertex) its path and query."""
        for key in ("base_url", "endpoint"):
            base = self.cfg.get(key)
            if isinstance(base, str) and base.rstrip("/") and url.startswith(base.rstrip("/")):
                return url[len(base.rstrip("/")):]
        u = urllib.parse.urlsplit(url)
        return u.path + ("?" + u.query if u.query else "")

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
                 "redaction_counts": md.get("redaction_counts"),
                 "prompt": canonical({"system": req.system, "messages": req.messages}),
                 "response": resp.text}
        if hasattr(self.audit, "append"):
            self.audit.append(event)
        else:
            self.audit(event)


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
            ledger, spend = Path(a.ledger), _lib("spend").ledger
            try:
                committed = spend.ledger_committed(ledger)
            except spend.UnreadableLedger as e:      # spend that cannot be counted is not zero
                print(f"unreadable ledger: {e}", file=sys.stderr)
                return 1
            print(f"ledger total: ${spend.ledger_total(ledger):.6f}")
            print(f"budget counts: ${committed:.6f} (spent, plus reserves still open)")
            held = spend.open_reserves(ledger)
            amounts = [Decimal(str(x.get("reserve_usd"))) for x in held]
            print(f"open reserves: ${sum(amounts, Decimal(0)):.6f} ({len(held)})")
            for x, amount in zip(held, amounts):
                print(f"  {x.get('id')}  ${amount}  opened {x.get('ts')}")
            return 0
        if a.cmd == "release":
            try:
                print(_lib("spend").ledger.release_reserve(Path(a.ledger), a.reserve_id, a.apply))
            except json.JSONDecodeError:
                raise
            except ValueError as e:            # an unknown, settled or released reserve id
                print(f"cannot release: {e}", file=sys.stderr)
                return 2
            return 0
        if a.cmd == "models":
            cfg = {}
            if a.config:
                cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
            table = load_price_table(a.pricing or "pricing.example.json", Path.cwd() if a.pricing else HERE)
            print(f"default: {cfg.get('provider', DEFAULTS['provider'])}/{cfg.get('model', DEFAULTS['model'])}")
            print(f"providers: {', '.join(sorted(PROVIDERS))}")
            print("priced (a model not listed is unpriced; a budget refuses it):")
            for k, row in sorted(table.items()):
                print(f"  {k:<45} read {row['read']}  {row['source']}")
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
    except LookupError as e:
        print(f"config error: a required module was not found: {e}", file=sys.stderr)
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
