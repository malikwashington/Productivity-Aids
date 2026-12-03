"""A polite HTTP GET client, a max-age file cache, and a verified gzip store for raw bytes.

`Fetcher.get(url)` sends a declared User-Agent, waits on a shared `RateLimiter` before
every request (retries and redirects included), and retries only what can succeed on a
second try: 429, 5xx, and network failures, including a connection dropped mid-body
(http.client.IncompleteRead is not an OSError, so `except OSError` alone lets it crash
the run). Any other 4xx raises at once. A Retry-After header is honoured, and one asking
for longer than `max_retry_after` ends the retries instead of being cut short. Bodies
over `max_bytes` are refused. Redirects are followed only within the same origin by
default, so a request is never silently re-aimed at another host.

`Fetcher.cached(url, path, max_age_hours)` returns a cached copy while it is young
enough and refetches otherwise. If the refetch fails and an old copy exists, the old
copy is returned, flagged `stale`, and its URL added to `fetcher.stale_used`: the run
carries on, and the caller fails it at the end (`return 1 if fetcher.stale_used`), so
an outage cannot pass for an up-to-date result.

`put_raw` keeps fetched bytes gzip-compressed (mtime 0, so equal bytes give equal
files) and returns the sha256 of the uncompressed bytes for the caller to record.
`read_raw(path, sha256)` reads them back and reports what went wrong as a status
(`absent`, `corrupt`, `error`) instead of an exception, so a batch job can record the
outcome per item and keep going.

Some hosts refuse clients that do not name a contact. `contact("APP_CONTACT")` reads
one from the environment or `.env` and fails with a message saying what to set.
"""
from __future__ import annotations

import email.utils
import gzip
import hashlib
import http.client
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import NamedTuple

from . import fsio

__all__ = ["FetchError", "MissingContact", "RateLimiter", "contact", "Fetcher", "Fetched",
           "Stored", "RawRead", "put_raw", "raw_path", "read_raw", "RAW_STATUSES"]

RAW_STATUSES = ("ok", "absent", "corrupt", "error")
_REDIRECTS = ("same_origin", "none", "any")
_MAX_HOPS = 5


class FetchError(RuntimeError):
    """A request failed for good: a refused status, retries exhausted, a refused
    redirect, or an oversized body. `status` is the last HTTP status, None for a
    network failure or a refusal made locally."""

    def __init__(self, message: str, url: str, status: int | None = None):
        super().__init__(message)
        self.url = url
        self.status = status


class MissingContact(RuntimeError):
    """The required contact value is not set, or cannot go into a header."""


class RateLimiter:
    """At most `per_second` calls to `wait()` per second, across threads.

    Each caller reserves the next free slot under the lock and sleeps outside it, so
    waiting threads do not queue on the lock and slots are handed out in order. Uses
    the monotonic clock: a wall-clock jump cannot stall or burst requests."""

    def __init__(self, per_second: float, *, clock=time.monotonic, sleeper=time.sleep):
        if not per_second > 0:
            raise ValueError(f"per_second must be positive, not {per_second!r}")
        self.interval = 1.0 / per_second
        self._clock, self._sleeper = clock, sleeper
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        if slot > now:
            self._sleeper(slot - now)


def _header_safe(value: str) -> bool:
    return all(" " <= ch <= "~" for ch in value)


def _env_file_value(env_file: str, name: str) -> str:
    try:
        with open(env_file, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return ""
    value = ""
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, rest = line.partition("=")
        if sep and key.strip() == name:
            rest = rest.strip()
            if len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in "\"'":
                rest = rest[1:-1]
            value = rest.strip()   # last assignment wins, as in a shell
    return value


def contact(name: str, *, env_file: str | None = ".env", purpose: str = "") -> str:
    """The value of `name` from the environment, else from `env_file`.

    Raises MissingContact, saying what to set, when neither has a non-blank value, and
    when the value holds characters that cannot go into an HTTP header (a newline would
    split the request). `purpose` is added to the message, e.g. "the API asks every
    client for an email address"."""
    value = os.environ.get(name, "").strip()
    if not value and env_file:
        value = _env_file_value(env_file, name)
    why = f" ({purpose})" if purpose else ""
    if not value:
        where = f" or in {env_file}" if env_file else ""
        raise MissingContact(f"set {name} in the environment{where}{why}")
    if not _header_safe(value):
        raise MissingContact(f"{name} must be printable ASCII on one line{why}")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # None makes urllib raise HTTPError with the 3xx status, and Fetcher decides.
        return None


def _urllib_transport(url: str, headers: dict, timeout: float, max_bytes: int):
    """GET and return (status, lower-cased headers, body). The body is read up to
    max_bytes + 1, enough for the caller to see it was too long without holding it all.
    Failures without a status raise OSError or http.client.HTTPException."""
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        with exc:            # an HTTPError holds the open response; close it
            return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, b""
    with response:
        headers = {k.lower(): v for k, v in response.headers.items()}
        body = response.read(max_bytes + 1)
    # read(n) returns short when the peer closes early instead of raising IncompleteRead
    # as read() does, so a truncated body would pass as a whole one.
    declared = headers.get("content-length", "")
    if declared.isdigit() and len(body) < int(declared) and len(body) <= max_bytes:
        raise http.client.IncompleteRead(body, int(declared) - len(body))
    return response.status, headers, body


def _retry_after(value, now: float) -> float | None:
    """Seconds to wait from a Retry-After header (delta seconds or an HTTP date)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - now)


def _origin(url: str) -> tuple:
    parts = urllib.parse.urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    try:
        port = parts.port or default
    except ValueError:
        port = None
    return parts.scheme, (parts.hostname or "").lower(), port


class Fetched(NamedTuple):
    data: bytes
    source: str            # "cache", "network" or "stale"
    error: str | None = None

    @property
    def stale(self) -> bool:
        return self.source == "stale"


class Fetcher:
    """GET with a User-Agent, a rate limit, bounded retries and a size cap.

    `user_agent` is required: hosts that ask clients to identify themselves want a
    product name and a contact, e.g. f"acme-research {contact('APP_CONTACT')}".
    Pass `limiter` to share one RateLimiter between Fetchers aimed at the same host;
    otherwise each gets its own at `per_second`. `redirects` is "same_origin"
    (default: same scheme, host and port), "none", or "any". `transport` and `sleeper`
    exist for tests; a transport is `(url, headers, timeout, max_bytes) -> (status,
    headers, body)` and raises OSError or HTTPException when there is no status."""

    def __init__(self, user_agent: str, *, per_second: float = 5.0,
                 limiter: RateLimiter | None = None, retries: int = 3,
                 timeout: float = 60.0, max_bytes: int = 100 * 2**20,
                 backoff: float = 2.0, max_retry_after: float = 120.0,
                 redirects: str = "same_origin", transport=None, sleeper=time.sleep,
                 clock=time.time):
        if not isinstance(user_agent, str) or not user_agent.strip():
            raise ValueError("user_agent must be a non-empty string")
        if not _header_safe(user_agent):
            raise ValueError("user_agent must be printable ASCII on one line")
        if redirects not in _REDIRECTS:
            raise ValueError(f"redirects must be one of {', '.join(_REDIRECTS)}")
        if retries < 0 or max_bytes < 1:
            raise ValueError("retries must be >= 0 and max_bytes >= 1")
        self.user_agent = user_agent
        self.limiter = limiter or RateLimiter(per_second)
        self.retries, self.timeout, self.max_bytes = retries, timeout, max_bytes
        self.backoff, self.max_retry_after = backoff, max_retry_after
        self.redirects = redirects
        self._transport = transport or _urllib_transport
        self._sleeper, self._clock = sleeper, clock
        self.stale_used: list[str] = []

    def get(self, url: str) -> bytes:
        """The body of a 200 response, following permitted redirects. Raises
        FetchError for anything else; never returns a partial body."""
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise FetchError(f"not an http(s) URL: {url}", url)
        current = url
        for _ in range(_MAX_HOPS + 1):
            status, headers, body = self._request(current, url)
            if status == 200:
                if len(body) > self.max_bytes:
                    raise FetchError(f"{current}: body exceeds {self.max_bytes} bytes",
                                     url, status)
                return body
            if status not in (301, 302, 303, 307, 308):
                raise FetchError(f"{current}: HTTP status {status}", url, status)
            current = self._follow(current, headers.get("location"), url, status)
        raise FetchError(f"{url}: more than {_MAX_HOPS} redirects", url)

    def _follow(self, current, location, url, status) -> str:
        if not location:
            raise FetchError(f"{current}: HTTP {status} without a Location", url, status)
        target = urllib.parse.urljoin(current, location)
        if urllib.parse.urlsplit(target).scheme not in ("http", "https"):
            raise FetchError(f"{current}: redirect to non-http URL {target} refused",
                             url, status)
        if self.redirects == "none" or (self.redirects == "same_origin"
                                        and _origin(target) != _origin(current)):
            raise FetchError(f"{current}: redirect to {target} refused "
                             f"(redirects={self.redirects!r})", url, status)
        return target

    def _request(self, current: str, url: str):
        headers = {"User-Agent": self.user_agent}
        for attempt in range(self.retries + 1):
            self.limiter.wait()
            try:
                status, response_headers, body = self._transport(
                    current, headers, self.timeout, self.max_bytes)
            except (OSError, http.client.HTTPException) as exc:
                status, response_headers, body = None, {}, b""
                failure = f"{type(exc).__name__}: {exc}"
            retryable = status is None or status == 429 or 500 <= status < 600
            if not retryable:
                return status, response_headers, body
            if status is not None:
                failure = f"HTTP status {status}"
            delay = min(self.backoff * 2 ** attempt, 60.0)
            asked = _retry_after(response_headers.get("retry-after"), self._clock())
            if asked is not None:
                if asked > self.max_retry_after:
                    raise FetchError(f"{current}: {failure}; server asks to retry after "
                                     f"{asked:.0f}s, over max_retry_after", url, status)
                delay = asked
            if attempt == self.retries:
                raise FetchError(f"{current}: {failure} after {attempt + 1} attempt(s)",
                                 url, status)
            self._sleeper(delay)
        raise AssertionError("unreachable")

    def cached(self, url: str, path: str, max_age_hours: float | None = None) -> Fetched:
        """The cached copy at `path` if present and no older than `max_age_hours`
        (None: any age), else a fresh copy, written to `path` atomically.

        When the refetch fails and a copy exists, returns it with source "stale" and
        the error, and appends `url` to `self.stale_used`. With no copy, the
        FetchError propagates. Only FetchError falls back; a bug still raises."""
        try:
            age_hours = (time.time() - os.stat(path).st_mtime) / 3600
        except FileNotFoundError:
            age_hours = None
        if age_hours is not None and (max_age_hours is None or age_hours <= max_age_hours):
            with open(path, "rb") as fh:
                return Fetched(fh.read(), "cache")
        try:
            data = self.get(url)
        except FetchError as exc:
            if age_hours is None:
                raise
            with open(path, "rb") as fh:
                old = fh.read()
            self.stale_used.append(url)
            return Fetched(old, "stale", str(exc))
        fsio.atomic_write_bytes(path, data)
        return Fetched(data, "network")


class Stored(NamedTuple):
    path: str
    sha256: str        # of the uncompressed bytes
    size: int          # uncompressed


class RawRead(NamedTuple):
    status: str        # one of RAW_STATUSES
    data: bytes | None
    reason: str | None = None


def raw_path(root: str, key: str) -> str:
    """Where `put_raw` keeps `key`: `{root}/{key}.gz`. The key is a relative path of
    plain components; an absolute key or a `..` would escape `root`."""
    if not isinstance(key, str) or not key or "\x00" in key or key.startswith("/"):
        raise ValueError(f"raw key must be a relative path, not {key!r}")
    if any(part in ("", ".", "..") for part in key.split("/")):
        raise ValueError(f"raw key has an empty, '.' or '..' component: {key!r}")
    return os.path.join(root, key + ".gz")


def put_raw(root: str, data: bytes, key: str | None = None) -> Stored:
    """Store `data` gzip-compressed under `root` and return its path and sha256.

    With no `key` the store is content-addressed: the key is `ab/abcdef...`, the
    sha256 split after two characters so no directory grows too large. Record the
    returned sha256; `read_raw` checks against it."""
    data = bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    path = raw_path(root, key if key is not None else f"{digest[:2]}/{digest}")
    fsio.atomic_write_bytes(path, gzip.compress(data, mtime=0))
    return Stored(path, digest, len(data))


def read_raw(path: str | None, sha256: str | None, *,
             max_bytes: int | None = None) -> RawRead:
    """Read and verify bytes stored by `put_raw`. Never raises for a bad file.

    absent:  no path recorded, or no file there.
    corrupt: the file does not gunzip, or its bytes do not match `sha256`.
    error:   no sha256 recorded, the file could not be read, or it inflates past
             `max_bytes`.
    Only "ok" carries data; none of the others has read verified input."""
    if not path:
        return RawRead("absent", None, "no path recorded")
    if not sha256:
        return RawRead("error", None, "no sha256 recorded to verify against")
    try:
        with gzip.open(path, "rb") as fh:
            data = fh.read() if max_bytes is None else fh.read(max_bytes + 1)
    except FileNotFoundError:
        return RawRead("absent", None, "file not found")
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        # BadGzipFile is an OSError, so it is caught before the generic case.
        return RawRead("corrupt", None, f"gunzip failed: {type(exc).__name__}: {exc}")
    except OSError as exc:
        return RawRead("error", None, f"{type(exc).__name__}: {exc}")
    if max_bytes is not None and len(data) > max_bytes:
        return RawRead("error", None, f"inflates past {max_bytes} bytes")
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        return RawRead("corrupt", None, f"sha256 is {digest}, expected {sha256}")
    return RawRead("ok", data)
