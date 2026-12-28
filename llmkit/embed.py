"""Text embedders over stdlib urllib: OpenAI, Voyage, and a hashing fake for tests.

Every embedder has `name`, `dims` and `embed(texts, kind, usage=None) -> float32 array`
of shape
(len(texts), dims) with unit-length rows (an all-zero row stays zero). `kind` is
"passage" or "query"; Voyage embeds the two differently, the others ignore it. The
name and dims are what `vecindex` binds an index to, so two embedders with the same
name must produce comparable vectors.

The HTTP embedders read their key from the environment only, and fail at construction
naming the variable when it is missing, so nothing is spent or written first. They
batch by input count and by characters, retry 429, 5xx and network failures with
backoff, and refuse redirects: a redirect would carry the bearer token to whatever host
the response names. Every returned vector is checked (count, index, dims, finite)
before it is used; a provider that answers with the wrong shape raises instead of
quietly mis-assigning vectors to texts.

Queries are bounded in time, because someone is waiting on them: by default 8 seconds
for the whole `embed` call, at most 5 per request, 2 retries instead of the indexing
schedule, and no backoff sleep that would end past the deadline. Each query request
runs in a daemon thread, since a socket timeout bounds neither DNS resolution nor a
body that trickles in; a request still running at its limit is abandoned, not joined.
Passages (index building) keep the longer timeout and the full retry schedule.

Pass a dict as `usage` to accumulate `calls` and `tokens` across calls, for
`pricing.embedding_cost`. `tokens` becomes None, and stays None, as soon as one
response omits its token count, so a partial count is never mistaken for the total.

`HashingEmbedder` is the stdlib feature-hashing embedder: signed blake2b hashing of
word and word-pair features into `dim` buckets, returned as plain lists and not
normalised. rag-lite stores its vectors, so its output must not change. `FakeEmbedder`
is the same hashing, normalised into the array shape the other embedders return. It is
deterministic and offline, and texts that share words score higher than texts that do
not, which is enough to test retrieval plumbing. It knows nothing about meaning.

The HTTP embedders send text to a provider, so they require `privacy=` (see
outbound-privacy): a redaction policy or an explicit opt-out, each with an approval_ref.
It is loaded at construction, so a missing decision raises before any text is sent, and
`embed` sends `gate.redact_text(text)` for every input. The fake and hashing embedders send
nothing and take none.

The fake and HTTP embedders need numpy, imported on first use so the rest of llmkit
works without it.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import List

__all__ = ["EmbedError", "FakeEmbedder", "HashingEmbedder", "OpenAIEmbedder", "VoyageEmbedder",
           "load_embedder", "KINDS"]

KINDS = ("passage", "query")


def _numpy():
    try:
        import numpy
    except ImportError as exc:
        raise ImportError("llmkit.embed needs numpy: pip install numpy "
                          "(or pip install -r requirements.txt)") from exc
    return numpy


class EmbedError(RuntimeError):
    """The provider could not be reached, refused the request, or returned vectors
    that fail validation. Also raised for a missing or malformed API key."""


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {', '.join(KINDS)}")


_STOPWORDS = frozenset("a an and are as at be by for from has have in is it its of on or that the to "
                       "was were will with this these those not no but if then so do does".split())
_WORD = re.compile(r"\w+", re.UNICODE)


def _tokens(text) -> list:
    out = []
    for tok in _WORD.findall((text or "").lower()):
        if tok in _STOPWORDS:
            continue
        out.append(tok)
        if "_" in tok:
            out.extend(p for p in tok.split("_") if p and p not in _STOPWORDS)
    return out


class HashingEmbedder:
    """Offline, deterministic feature-hashing embedder; standard library only.

    Each word and each adjacent word pair is hashed (blake2b) to one of `dim` buckets
    and adds +1 or -1 there. Vectors are lists of floats and are not normalised."""

    def __init__(self, dim: int = 256):
        if not isinstance(dim, int) or isinstance(dim, bool) or dim < 1:
            raise ValueError(f"dim must be a positive int, not {dim!r}")
        self.dim = dim

    def _vector(self, text, max_tokens=None) -> list:
        v = [0.0] * self.dim
        toks = _tokens(text)[:max_tokens]
        for feature in toks + [a + " " + b for a, b in zip(toks, toks[1:])]:
            h = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            v[int.from_bytes(h[:4], "little") % self.dim] += 1.0 if h[4] & 1 else -1.0
        return v

    def embed(self, texts: list) -> List[List[float]]:
        return [self._vector(t) for t in texts]


class FakeEmbedder:
    """Deterministic bag-of-hashed-words vectors; no network, no key.

    Named `fake-{dims}`, so an index built with one size refuses to open with
    another. The vectors are `HashingEmbedder`'s, scaled to unit length."""

    def __init__(self, dims: int = 16, max_tokens: int = 512):
        if not isinstance(dims, int) or isinstance(dims, bool) or dims < 1:
            raise ValueError(f"dims must be a positive int, not {dims!r}")
        self.name = f"fake-{dims}"
        self.dims = dims
        self.max_tokens = max_tokens
        self._hashing = HashingEmbedder(dims)

    def embed(self, texts, kind, usage=None):
        """`usage`, if given, gets `calls` and `tokens` keys at 0: nothing is billed."""
        np = _numpy()
        _check_kind(kind)
        if usage is not None:
            usage.setdefault("calls", 0)
            usage.setdefault("tokens", 0)
        texts = list(texts)
        rows = np.zeros((len(texts), self.dims), dtype=np.float32)
        for row, text in zip(rows, texts):
            row[:] = self._hashing._vector(text, self.max_tokens)
            length = np.linalg.norm(row)
            if length:
                row /= length
        return rows


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Returning None makes urllib raise HTTPError with the 3xx code, which is not
        # retried: the Authorization header never leaves the configured endpoint.
        return None


def _http_transport(url: str, headers: dict, body: bytes, timeout: float = 30.0):
    """POST and return (status, body bytes). Errors with a status come back as that
    status with an empty body; failures without one raise OSError or HTTPException."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request,
                                                             timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        with exc:            # the error carries an open response
            return exc.code, b""


def _read_key(env: str) -> str:
    key = os.environ.get(env, "").strip()
    if not key:
        raise EmbedError(f"no embedding API key: set {env} in the environment")
    # The key goes into a header; anything outside printable ASCII would either be
    # rejected by http.client or split the header.
    if any(not "!" <= ch <= "~" for ch in key):
        raise EmbedError(f"{env} contains whitespace or non-ASCII characters")
    return key


# Timeouts as raised by a socket read, by urlopen, and by Future.result. On 3.9 the
# last two are not TimeoutError subclasses (they became aliases in 3.10 and 3.11).
_TIMEOUTS = (TimeoutError, socket.timeout, concurrent.futures.TimeoutError)


class _HTTPEmbedder:
    _default_model = ""
    _default_dims = 0
    _default_env = ""
    _endpoint = ""

    def __init__(self, model: str | None = None, dims: int | None = None, *,
                 key_env: str | None = None, endpoint: str | None = None,
                 max_inputs: int, max_characters: int, retries: int,
                 timeout: float = 30.0, query_deadline: float = 8.0,
                 query_timeout: float = 5.0, query_retries: int = 2,
                 transport=None, sleeper=time.sleep, clock=time.monotonic,
                 privacy: dict | None):
        self.name = model or self._default_model
        self.dims = int(dims if dims is not None else self._default_dims)
        if self.dims < 1:
            raise ValueError(f"dims must be positive, not {dims!r}")
        self.key_env = key_env or self._default_env
        self.endpoint = endpoint or self._endpoint
        self.max_inputs, self.max_characters = max_inputs, max_characters
        self.retries = retries
        self.timeout = timeout
        self.query_deadline, self.query_timeout = query_deadline, query_timeout
        self.query_retries = query_retries
        # A custom transport is called as transport(url, headers, body) and owns its
        # own timeout; query requests are still cut off at the query limits.
        self._transport = transport
        self._sleeper = sleeper
        self._clock = clock
        self._key = _read_key(self.key_env)
        from ._kit import load_privacy      # lazily: the offline embedders need only this file
        self._gate = load_privacy(privacy, who=type(self).__name__)

    def __repr__(self):
        # Spelled out so the key attribute never reaches a log through repr().
        return f"{type(self).__name__}(name={self.name!r}, dims={self.dims})"

    def _payload(self, batch, kind) -> dict:
        raise NotImplementedError

    def embed(self, texts, kind, usage=None):
        np = _numpy()
        _check_kind(kind)
        if usage is not None:
            usage.setdefault("calls", 0)
            usage.setdefault("tokens", 0)
        texts = list(texts)
        rows = np.empty((len(texts), self.dims), dtype=np.float32)
        if not texts:
            return rows
        deadline = self._clock() + self.query_deadline if kind == "query" else None
        headers = {"Authorization": f"Bearer {self._key}",
                   "Content-Type": "application/json"}
        start, batch, characters = 0, [], 0
        for i, text in enumerate(texts):
            text = self._gate.redact_text(text or " ") or " "   # providers reject empty input
            if batch and (len(batch) == self.max_inputs
                          or characters + len(text) > self.max_characters):
                self._embed_batch(batch, kind, headers, rows[start:i], deadline, usage)
                start, batch, characters = i, [], 0
            batch.append(text)
            characters += len(text)
        self._embed_batch(batch, kind, headers, rows[start:], deadline, usage)
        return rows

    def _send(self, headers, body, timeout):
        if self._transport is not None:
            return self._transport(self.endpoint, headers, body)
        return _http_transport(self.endpoint, headers, body, timeout)

    def _bounded_send(self, headers, body, deadline):
        timed_out = EmbedError(f"{self.name}: query request timed out")
        now = self._clock()
        request_deadline = min(now + self.query_timeout, deadline)
        timeout = request_deadline - now
        if timeout <= 0:
            raise timed_out
        future = concurrent.futures.Future()

        def request():
            try:
                future.set_result(self._send(headers, body, timeout))
            except BaseException as exc:
                future.set_exception(exc)

        threading.Thread(target=request, daemon=True).start()
        try:
            response = future.result(timeout=max(0.0, request_deadline - self._clock()))
        except _TIMEOUTS:
            raise timed_out from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, _TIMEOUTS):
                raise timed_out from None
            raise
        # A reply that arrives after its limit is not used: the limit is the promise.
        if self._clock() >= request_deadline:
            raise timed_out
        return response

    def _embed_batch(self, batch, kind, headers, rows, deadline=None, usage=None):
        body = json.dumps(self._payload(batch, kind), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
        retries = self.retries if deadline is None else self.query_retries
        for attempt in range(retries + 1):
            try:
                if deadline is None:
                    status, response = self._send(headers, body, self.timeout)
                else:
                    status, response = self._bounded_send(headers, body, deadline)
            except (OSError, http.client.HTTPException):
                # HTTPException covers a connection dropped mid-body (IncompleteRead),
                # which is as transient as a refused connection.
                status = None
            if status == 200:
                if usage is not None:
                    usage["calls"] += 1
                self._read_vectors(response, rows, usage)
                return
            retryable = status is None or status == 429 or 500 <= status < 600
            delay = min(2 ** attempt, 30)
            if (not retryable or attempt == retries
                    or (deadline is not None and self._clock() + delay >= deadline)):
                if status is None:
                    raise EmbedError(f"{self.name}: network error after "
                                     f"{attempt + 1} attempt(s)")
                raise EmbedError(f"{self.name}: HTTP status {status}")
            self._sleeper(delay)

    def _read_vectors(self, response, rows, usage=None):
        np = _numpy()
        bad = EmbedError(f"{self.name}: response vectors failed validation")
        try:
            result = json.loads(response)
            if usage is not None and usage["tokens"] is not None:
                # Counted before the vectors are checked: the call was billed either way.
                reported = result.get("usage") if isinstance(result, dict) else None
                tokens = reported.get("total_tokens") if isinstance(reported, dict) \
                    else None
                usage["tokens"] = (usage["tokens"] + tokens
                                   if type(tokens) is int and tokens >= 0 else None)
            data = result["data"]
            if not isinstance(data, list) or len(data) != len(rows):
                raise bad
            seen = set()
            for item in data:
                index = item["index"]
                if type(index) is not int or not 0 <= index < len(rows) or index in seen:
                    raise bad
                values = item["embedding"]
                if (not isinstance(values, list) or len(values) != self.dims
                        or any(type(v) not in (int, float) for v in values)):
                    raise bad
                vector = np.asarray(values, dtype=np.float64)
                if not np.isfinite(vector).all():
                    raise bad
                # Scale to the largest component first so squaring cannot overflow.
                scale = np.max(np.abs(vector))
                if scale:
                    vector /= scale
                    vector /= np.linalg.norm(vector)
                rows[index] = vector
                seen.add(index)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise bad from None


class OpenAIEmbedder(_HTTPEmbedder):
    """OpenAI `/v1/embeddings`; key from `$OPENAI_API_KEY` unless `key_env` names
    another variable. `dims` is sent as `dimensions`, which the text-embedding-3
    models truncate to."""

    _default_model = "text-embedding-3-small"
    _default_dims = 512
    _default_env = "OPENAI_API_KEY"
    _endpoint = "https://api.openai.com/v1/embeddings"

    def __init__(self, model: str | None = None, dims: int | None = None, *,
                 max_inputs: int = 256, max_characters: int = 250_000,
                 retries: int = 5, **kwargs):
        super().__init__(model, dims, max_inputs=max_inputs,
                         max_characters=max_characters, retries=retries, **kwargs)

    def _payload(self, batch, kind):
        return {"model": self.name, "dimensions": self.dims, "input": batch}


class VoyageEmbedder(_HTTPEmbedder):
    """Voyage `/v1/embeddings`; key from `$VOYAGE_API_KEY` unless `key_env` names
    another variable. Queries and passages are sent with their own `input_type`.
    A non-default `dims` is sent as `output_dimension`."""

    _default_model = "voyage-4-large"
    _default_dims = 1024
    _default_env = "VOYAGE_API_KEY"
    _endpoint = "https://api.voyageai.com/v1/embeddings"

    def __init__(self, model: str | None = None, dims: int | None = None, *,
                 max_inputs: int = 64, max_characters: int = 100_000,
                 retries: int = 8, **kwargs):
        super().__init__(model, dims, max_inputs=max_inputs,
                         max_characters=max_characters, retries=retries, **kwargs)

    def _payload(self, batch, kind):
        payload = {"model": self.name, "input": batch,
                   "input_type": "query" if kind == "query" else "document"}
        if self.dims != self._default_dims:
            payload["output_dimension"] = self.dims
        return payload


def load_embedder(name: str, **kwargs):
    """An embedder from a name, as stored in an index header.

    "fake" or "fake-N" gives a FakeEmbedder (16 or N dims). "openai", "voyage", their
    default model names, or "openai:MODEL" / "voyage:MODEL" give the HTTP embedders;
    `kwargs` (dims, key_env, transport, ...) are passed through."""
    name = name or ""
    if name == "fake":
        return FakeEmbedder(**kwargs)
    match = re.fullmatch(r"fake-0*([1-9][0-9]*)", name)
    if match:
        return FakeEmbedder(int(match.group(1)), **kwargs)
    for cls, prefix in ((OpenAIEmbedder, "openai"), (VoyageEmbedder, "voyage")):
        if name in (prefix, cls._default_model):
            return cls(**kwargs)
        if name.startswith(prefix + ":") and name[len(prefix) + 1:]:
            return cls(name[len(prefix) + 1:], **kwargs)
    raise ValueError(f"unknown embedder {name!r}; expected fake, fake-N, openai, "
                     "voyage, openai:MODEL or voyage:MODEL")
