"""_tokenizer.py - keyed, deterministic, one-way tokens (HMAC-SHA256).

Shared helper, copied byte-identically into every module that tokenizes (sanitize, redact,
mask-clone, safe-extract, ...), so each module stands alone. Change it in one place, then copy it
everywhere; a token produced by one module must equal the token produced by another for the same
key, label and value, or joins across tools break.

Named _tokenizer, not _tokenize: CPython 3.12+ ships a built-in module called _tokenize, and a
built-in always wins over a file on sys.path, so a local _tokenize.py is silently never imported.

    key   = load_key("TOKEN_KEY")             # the env var NAME comes from config; never the value
    token(key, "a@example.com", "EMAIL")      # -> "EMAIL_3f9a0c1d2b4e"   (typed, stable)
    preserve(key, "4111111111111111", "CARD") # -> "8302945716620183"     (digits stay digits)
    shift_days(key, "customer-17", 30)        # -> -12                   (consistent per key)

Rules this helper enforces:
    - The key is read from an environment variable and is never written, logged or returned.
    - No key, no tokens: load_key raises KeyMissing, and every CLI maps that to exit 2 (fail closed).
      There is no "default key" - a default key is a published key.
    - Tokens are one-way. Same key + label + value -> same token (so joins survive); without the key
      they cannot be reversed or recomputed. `preserve` is format-preserving, NOT reversible FPE.
    - The label is part of the MAC input, so the same value under two labels gives unrelated tokens.
"""
from __future__ import annotations

import hashlib
import hmac
import os

TOKEN_HEX = 12          # 48 bits of digest in a token: collisions negligible below ~10^6 values
SEP = b"\x1f"           # unit separator between label and value inside the MAC input


class KeyMissing(Exception):
    """The tokenization key is not available. Callers must fail closed (exit 2)."""


def load_key(env_name: str) -> bytes:
    """Read the key from the env var called `env_name`. Raises KeyMissing when unset or short."""
    if not env_name or not isinstance(env_name, str):
        raise KeyMissing("no key env var named in config (set e.g. \"key_env\": \"TOKEN_KEY\")")
    value = os.environ.get(env_name, "")
    if not value:
        raise KeyMissing(f"env var {env_name} is not set; refusing to tokenize without a key")
    if len(value) < 16:
        raise KeyMissing(f"env var {env_name} holds fewer than 16 characters; use a longer key")
    return value.encode("utf-8")


def key_fingerprint(key: bytes) -> str:
    """A short, non-reversible id for the key, for manifests: proves which key, reveals nothing."""
    return hmac.new(key, b"key-fingerprint", hashlib.sha256).hexdigest()[:12]


def digest(key: bytes, value: str, label: str = "") -> str:
    """Full hex HMAC-SHA256 of label + value."""
    msg = label.encode("utf-8") + SEP + str(value).encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def token(key: bytes, value: str, label: str = "TOKEN", length: int = TOKEN_HEX) -> str:
    """Typed token: '<LABEL>_<hex>'. Empty values stay empty (a token of '' would be a constant)."""
    if value is None or value == "":
        return "" if value is not None else None
    label = (label or "TOKEN").upper()
    return f"{label}_{digest(key, value, label)[:length]}"


def _stream(key: bytes, value: str, label: str):
    """Endless keyed byte stream for value, used to pick replacement characters."""
    counter = 0
    while True:
        block = hmac.new(key, label.encode("utf-8") + SEP + str(value).encode("utf-8") + SEP
                         + str(counter).encode("ascii"), hashlib.sha256).digest()
        yield from block
        counter += 1


def preserve(key: bytes, value: str, label: str = "", letters: bool = False, keep_last: int = 0) -> str:
    """Format-preserving token: each digit becomes a keyed digit, punctuation and length are kept.

    letters=True also replaces ASCII letters (case kept). keep_last=N leaves the last N digits/
    letters unchanged (e.g. a last-4 display). Deterministic for key + label + value.
    """
    if value is None or value == "":
        return value
    value = str(value)
    eligible = [i for i, ch in enumerate(value)
                if ch.isdigit() and ch.isascii() or (letters and ch.isascii() and ch.isalpha())]
    keep = set(eligible[-keep_last:]) if keep_last > 0 else set()
    stream = _stream(key, value, (label or "").upper())
    out = []
    for i, ch in enumerate(value):
        if i in keep or i not in eligible:
            out.append(ch)
            continue
        b = next(stream)
        while b >= 250:                       # reject-sample: 250 is divisible by 10 -> no bias
            b = next(stream)
        if ch.isdigit():
            out.append(str(b % 10))
        else:
            while b >= 234:                   # 234 = 9 * 26
                b = next(stream)
            base = "A" if ch.isupper() else "a"
            out.append(chr(ord(base) + b % 26))
    return "".join(out)


def shift_days(key: bytes, entity_key: str, span: int = 30) -> int:
    """A consistent day offset in [-span, span] excluding 0, derived from the entity's key.

    Every date belonging to the same entity moves by the same amount, so intervals between that
    entity's events survive while the absolute dates do not.
    """
    if span < 1:
        raise ValueError("span must be >= 1")
    n = int(digest(key, entity_key, "DATESHIFT")[:8], 16) % (2 * span)
    return n - span if n < span else n - span + 1
