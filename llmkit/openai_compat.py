"""A runner for any OpenAI-compatible `/chat/completions` endpoint, over stdlib urllib.

DeepSeek, Moonshot/Kimi and vLLM speak the same request shape. What differs is a base
URL, the env var holding the key, a concurrency cap, and the field names they report
cache usage under, so those live in `PROVIDERS` as data rather than one module each.

The request declares no tools, so the model cannot read files, run commands or reach
the network whatever the prompt's untrusted text asks.

Prompts built with `join_prompt(prefix, suffix)` carry `PREFIX_MARKER` between a
byte-stable prefix (instructions, rubric, shared context) and the per-call suffix. The
runner hashes the prefix on every call so a cache miss can be attributed; see
`promptcache`. A prompt without the marker still runs, it just is not attributed.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request

from . import fsio, promptcache
from ._kit import pricing as _pricing
from .runners import RunnerError

pricing = _pricing()

__all__ = ["PROVIDERS", "PREFIX_MARKER", "PrefixChanged", "join_prompt", "split_prompt",
           "normalize_usage", "concurrency_cap", "OpenAICompatRunner", "make_runner"]

#: Not prose a document could plausibly contain. It sits inside the cached prefix, so
#: it costs nothing after the first call.
PREFIX_MARKER = "\n<<<LLMKIT:END-OF-PREFIX>>>\n"

#: cache_hit_path / cache_miss_path are dotted paths into the response's `usage`.
#: DeepSeek reports both top-level; the OpenAI shape (Moonshot, vLLM) nests cached
#: tokens under prompt_tokens_details and leaves the miss to be derived.
#: concurrency is the account-level cap the provider publishes, carried as data so a
#: caller can size its fan-out from it. Check the provider's docs; caps change.
PROVIDERS = {
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "env": ("DEEPSEEK_API_KEY",),
        "cache_hit_path": "prompt_cache_hit_tokens",
        "cache_miss_path": "prompt_cache_miss_tokens",
        "concurrency": {"deepseek-v4-pro": 500, "deepseek-v4-flash": 2500},
        "default_concurrency": 500,
    },
    "moonshot": {
        "base_url": "https://api.moonshot.ai/v1",
        "env": ("MOONSHOT_API_KEY",),
        "cache_hit_path": "prompt_tokens_details.cached_tokens",
        "cache_miss_path": None,
        "concurrency": {},
        "default_concurrency": 64,
    },
    "vllm": {
        "base_url": "http://127.0.0.1:8000/v1",
        "base_url_env": "VLLM_BASE_URL",
        "env": ("VLLM_API_KEY",),
        "key_optional": True,
        "cache_hit_path": "prompt_tokens_details.cached_tokens",
        "cache_miss_path": None,
        "concurrency": {},
        "default_concurrency": 256,
    },
}


class PrefixChanged(RunnerError):
    """The cacheable prefix differs from the run's first one. Every remaining call
    would miss, so the runner stops instead of paying full prefill on each."""


def join_prompt(prefix: str, suffix: str) -> str:
    """Build the prefix from raw strings (file contents read as text), not from
    `json.dumps` of parsed data: a re-serialization that moves one key or one space
    changes the hash and costs the whole cached prefix."""
    return prefix + PREFIX_MARKER + suffix


def split_prompt(prompt: str) -> tuple:
    """`(prefix, suffix)`; a prompt with no marker is all suffix."""
    idx = prompt.find(PREFIX_MARKER)
    if idx < 0:
        return "", prompt
    return prompt[:idx], prompt[idx + len(PREFIX_MARKER):]


def _dig(obj, path):
    if not path:
        return None
    for part in path.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj if isinstance(obj, int) and not isinstance(obj, bool) else None


def normalize_usage(usage: dict | None, cfg: dict) -> dict:
    """Provider usage as `{prompt, completion, cache_hit, cache_miss}`. `cache_hit` is
    None when the provider reported nothing, which is different from 0 ("nothing was
    cached"): treating silence as eviction would invent a finding."""
    usage = usage or {}
    prompt = usage.get("prompt_tokens")
    hit = _dig(usage, cfg.get("cache_hit_path"))
    miss = _dig(usage, cfg.get("cache_miss_path"))
    if miss is None and isinstance(prompt, int) and hit is not None:
        miss = max(prompt - hit, 0)
    return {"prompt": prompt, "completion": usage.get("completion_tokens"),
            "cache_hit": hit, "cache_miss": miss}


def concurrency_cap(provider: str, model: str) -> int:
    cfg = PROVIDERS[provider]
    return cfg["concurrency"].get(model, cfg["default_concurrency"])


class OpenAICompatRunner:
    """`runner(prompt, *, label="") -> str` over `/chat/completions`.

    Holds one run's cache state (the canonical prefix hash and the calibrated prefix
    size), so build a fresh runner per run. Safe to call from several threads; the
    cache state is updated under a lock. It does not rate-limit itself: bound the
    fan-out with `concurrency_cap`.

    With `prices` (a `pricing` table or one model's entry) each record also carries
    `cost_usd`, None when the response had no usable usage."""

    def __init__(self, *, base_url: str, model: str, cfg: dict, name: str,
                 api_key: str | None, ledger_path: str | None, run_label: str,
                 timeout: float, max_retries: int, temperature: float | None,
                 response_format: dict | None, stop_on_prefix_change: bool,
                 urlopen, sleep, prices: dict | None = None):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.cfg, self.name = model, cfg, name
        self._api_key = api_key
        self.ledger_path, self.run_label = ledger_path, run_label
        self.timeout, self.max_retries = timeout, max_retries
        self.temperature, self.response_format = temperature, response_format
        self.stop_on_prefix_change = stop_on_prefix_change
        self._urlopen, self._sleep = urlopen, sleep
        self.price = _resolve_price(prices, model) if prices is not None else None
        self._lock = threading.Lock()
        self.canonical_prefix_hash: str | None = None
        self.expected_prefix_tokens: int | None = None
        self._seen_prompts: set = set()
        self.calls = 0
        self.records: list = []

    def _post(self, body: dict) -> tuple:
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        delay = 2.0
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
            try:
                with self._urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8")), attempt
            except urllib.error.HTTPError as exc:
                # 429 (over the concurrency cap) and 5xx are worth waiting out here
                # rather than spending one of the caller's attempts on them.
                final = not (exc.code == 429 or exc.code >= 500) or attempt == self.max_retries
                detail = exc.read().decode("utf-8", "replace")[:400] if final and exc.fp else ""
                exc.close()          # the error carries an open response
                if final:
                    raise RunnerError(f"HTTP {exc.code} from {self.name}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt == self.max_retries:
                    raise RunnerError(f"{self.name} unreachable: {exc}") from exc
            except ValueError as exc:
                raise RunnerError(f"{self.name} returned a body that is not JSON") from exc
            self._sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")

    def __call__(self, prompt: str, *, label: str = "") -> str:
        prefix, _ = split_prompt(prompt)
        observed = promptcache.prefix_hash(prefix) if prefix else None
        whole = promptcache.prefix_hash(prompt)

        body = {"model": self.model,
                "messages": [{"role": "user", "content": prompt}], "stream": False}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.response_format is not None:
            body["response_format"] = self.response_format

        started = time.monotonic()
        payload, retries = self._post(body)
        elapsed = round(time.monotonic() - started, 2)

        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not choices:
            raise RunnerError(f"{label}: {self.name} returned no choices")
        text = (choices[0].get("message") or {}).get("content") or ""
        usage = normalize_usage(payload.get("usage"), self.cfg)
        hit = usage["cache_hit"]

        with self._lock:
            self.calls += 1
            expected, outcome = self.expected_prefix_tokens, None
            if observed is not None:
                outcome = promptcache.classify(expected=expected, hit=hit,
                                               canonical=self.canonical_prefix_hash,
                                               observed=observed)
                if self.canonical_prefix_hash is None:
                    self.canonical_prefix_hash = observed
                # Calibrate only on prompts not sent before: a retried identical prompt
                # can be served whole from cache, suffix included, and that is not the
                # prefix size. The first call's miss count is not used either, because
                # it covers the suffix too.
                if (hit and whole not in self._seen_prompts
                        and observed == self.canonical_prefix_hash):
                    self.expected_prefix_tokens = max(expected or 0, hit)
            self._seen_prompts.add(whole)
            record = {"run": self.run_label, "label": label, "call": self.calls,
                      "provider": self.name, "model": self.model,
                      "prefix_hash": observed, "canonical": self.canonical_prefix_hash,
                      "expected": expected, "hit": hit, "miss": usage["cache_miss"],
                      "prompt_tokens": usage["prompt"],
                      "completion_tokens": usage["completion"],
                      "outcome": outcome, "retries": retries, "seconds": elapsed}
            if self.price is not None:
                record["cost_usd"] = pricing.cost(usage, self.price)
            self.records.append(record)
        if self.ledger_path:
            promptcache.append(record, path=self.ledger_path)

        if self.stop_on_prefix_change and promptcache.is_defect(outcome):
            raise PrefixChanged(
                f"{label}: the cacheable prefix changed ({self.canonical_prefix_hash} -> "
                f"{observed}). Something volatile (a path, a count, an id, a "
                "re-serialized dict) is in the prefix; every remaining call would miss.")
        return text


def _resolve_price(prices: dict, model: str) -> dict:
    # Checked when the runner is built: a typo in the table or an unpriced model
    # should stop the run before the first call is paid for, not leave its cost blank.
    price = pricing.price_for(prices, model)
    if price is None:
        raise RunnerError(f"no price for model {model!r} in the price table")
    errors = pricing.validate_price(price)
    if errors:
        raise RunnerError(f"bad price for model {model!r}: " + "; ".join(errors))
    return price


def _resolve_key(names, optional: bool) -> str | None:
    for name in names:
        key = os.environ.get(name, "").strip()
        if key:
            return key
    if optional:
        return None
    raise RunnerError(f"no API key: none of {', '.join(names)} is set in the environment")


def make_runner(provider_or_base_url: str, model: str, *, api_key_env=None,
                cache_hit_path: str | None = None, cache_miss_path: str | None = None,
                ledger_path: str | None = None, run_label: str = "run",
                timeout: float = 900.0, max_retries: int = 4,
                temperature: float | None = None, response_format: dict | None = None,
                stop_on_prefix_change: bool = True, prices: dict | None = None,
                urlopen=urllib.request.urlopen, sleep=time.sleep) -> OpenAICompatRunner:
    """A runner for a `PROVIDERS` name or any OpenAI-compatible base URL.

    The key is read from the environment only (`api_key_env`, a name or tuple of names,
    overrides the provider's), never taken as an argument where it would end up in
    shell history or `ps`. A base URL needs `api_key_env` unless the server takes no
    key. The key, the ledger path and `prices` (a `pricing.load_prices` table or one
    model's entry) are all checked here, so a missing key, a ledger outside the fsio
    write roots or an unpriced model fails before anything is spent.

    `urlopen` and `sleep` are seams for tests. 429 and 5xx are retried `max_retries`
    times with doubling backoff from 2s; anything else raises `RunnerError` at once."""
    target = (provider_or_base_url or "").strip()
    if target.startswith(("http://", "https://")):
        name, base_url = target, target
        cfg = {"cache_hit_path": "prompt_tokens_details.cached_tokens",
               "cache_miss_path": None}
        env_names, optional = (), api_key_env is None
    else:
        name = target.lower()
        if name not in PROVIDERS:
            raise RunnerError(f"unknown provider {provider_or_base_url!r}; known: "
                              f"{', '.join(sorted(PROVIDERS))}, or pass a base URL")
        cfg = PROVIDERS[name]
        base_url = os.environ.get(cfg.get("base_url_env") or "", "") or cfg["base_url"]
        env_names, optional = cfg["env"], cfg.get("key_optional", False)
    if api_key_env is not None:
        env_names = (api_key_env,) if isinstance(api_key_env, str) else tuple(api_key_env)
    if cache_hit_path is not None or cache_miss_path is not None:
        cfg = dict(cfg)
        if cache_hit_path is not None:
            cfg["cache_hit_path"] = cache_hit_path
        if cache_miss_path is not None:
            cfg["cache_miss_path"] = cache_miss_path
    if ledger_path:
        fsio.assert_write_allowed(ledger_path)
    return OpenAICompatRunner(
        base_url=base_url, model=model, cfg=cfg, name=name,
        api_key=_resolve_key(env_names, optional), ledger_path=ledger_path,
        run_label=run_label, timeout=timeout, max_retries=max_retries,
        temperature=temperature, response_format=response_format,
        stop_on_prefix_change=stop_on_prefix_change, urlopen=urlopen, sleep=sleep,
        prices=prices)
