"""Text embedders over stdlib urllib: OpenAI, Voyage, and a hashing fake for tests.

Every embedder has `name`, `dims` and `embed(texts, kind) -> float32 array` of shape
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

`FakeEmbedder` hashes words into buckets. It is deterministic and offline, and texts
that share words score higher than texts that do not, which is enough to test
retrieval plumbing. It knows nothing about meaning.

Needs numpy, imported on first use so the rest of llmkit works without it.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request

__all__ = ["EmbedError", "FakeEmbedder", "OpenAIEmbedder", "VoyageEmbedder",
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


class FakeEmbedder:
    """Deterministic bag-of-hashed-words vectors; no network, no key.

    Named `fake-{dims}`, so an index built with one size refuses to open with
    another."""

    def __init__(self, dims: int = 16, max_tokens: int = 512):
        if not isinstance(dims, int) or isinstance(dims, bool) or dims < 1:
            raise ValueError(f"dims must be a positive int, not {dims!r}")
        self.name = f"fake-{dims}"
        self.dims = dims
        self.max_tokens = max_tokens

    def embed(self, texts, kind):
        np = _numpy()
        _check_kind(kind)
        texts = list(texts)
        rows = np.zeros((len(texts), self.dims), dtype=np.float32)
        for row, text in zip(rows, texts):
            for token in re.findall(r"[^\W_]+", (text or "").lower())[:self.max_tokens]:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                position = int.from_bytes(digest[:4], "big") % self.dims
                row[position] += 1.0 if digest[4] % 2 == 0 else -1.0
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


class _HTTPEmbedder:
    _default_model = ""
    _default_dims = 0
    _default_env = ""
    _endpoint = ""

    def __init__(self, model: str | None = None, dims: int | None = None, *,
                 key_env: str | None = None, endpoint: str | None = None,
                 max_inputs: int, max_characters: int, retries: int,
                 timeout: float = 30.0, transport=None, sleeper=time.sleep):
        self.name = model or self._default_model
        self.dims = int(dims if dims is not None else self._default_dims)
        if self.dims < 1:
            raise ValueError(f"dims must be positive, not {dims!r}")
        self.key_env = key_env or self._default_env
        self.endpoint = endpoint or self._endpoint
        self.max_inputs, self.max_characters = max_inputs, max_characters
        self.retries = retries
        self._transport = transport or (
            lambda url, headers, body: _http_transport(url, headers, body, timeout))
        self._sleeper = sleeper
        self._key = _read_key(self.key_env)

    def __repr__(self):
        # Spelled out so the key attribute never reaches a log through repr().
        return f"{type(self).__name__}(name={self.name!r}, dims={self.dims})"

    def _payload(self, batch, kind) -> dict:
        raise NotImplementedError

    def embed(self, texts, kind):
        np = _numpy()
        _check_kind(kind)
        texts = list(texts)
        rows = np.empty((len(texts), self.dims), dtype=np.float32)
        if not texts:
            return rows
        headers = {"Authorization": f"Bearer {self._key}",
                   "Content-Type": "application/json"}
        start, batch, characters = 0, [], 0
        for i, text in enumerate(texts):
            text = text or " "            # providers reject empty input
            if batch and (len(batch) == self.max_inputs
                          or characters + len(text) > self.max_characters):
                self._embed_batch(batch, kind, headers, rows[start:i])
                start, batch, characters = i, [], 0
            batch.append(text)
            characters += len(text)
        self._embed_batch(batch, kind, headers, rows[start:])
        return rows

    def _embed_batch(self, batch, kind, headers, rows):
        body = json.dumps(self._payload(batch, kind), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
        for attempt in range(self.retries + 1):
            try:
                status, response = self._transport(self.endpoint, headers, body)
            except (OSError, http.client.HTTPException):
                # HTTPException covers a connection dropped mid-body (IncompleteRead),
                # which is as transient as a refused connection.
                status = None
            if status == 200:
                self._read_vectors(response, rows)
                return
            retryable = status is None or status == 429 or 500 <= status < 600
            if not retryable or attempt == self.retries:
                if status is None:
                    raise EmbedError(f"{self.name}: network error after "
                                     f"{attempt + 1} attempt(s)")
                raise EmbedError(f"{self.name}: HTTP status {status}")
            self._sleeper(min(2 ** attempt, 30))

    def _read_vectors(self, response, rows):
        np = _numpy()
        bad = EmbedError(f"{self.name}: response vectors failed validation")
        try:
            data = json.loads(response)["data"]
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
