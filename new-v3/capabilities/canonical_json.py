"""Capability: a byte-stable canonical form for a structure, because `sort_keys=True` is not a
fingerprint.

Design problem:
    Hashing a structure to detect change is routine, and `json.dumps(obj, sort_keys=True)` is the usual
    way. It is not stable, and every way it fails produces a digest that changes when the data did not --
    which trains everyone to ignore the alarm.

    - **Separators.** The default is `", "` and `": "`. One caller omits `separators=(",", ":")` and the
      same object hashes differently in two places.
    - **Non-ASCII.** `ensure_ascii` defaults to True, so a name with an accent becomes `\\u00e9` in one
      path and the literal byte in another the moment somebody passes `ensure_ascii=False`.
    - **Floats.** `repr` of a float is platform- and version-sensitive at the edges, and `1.0` versus `1`
      is a different digest for an arithmetically identical value. Worse, `float("nan")` serializes to the
      literal `NaN`, which is not JSON and which no two readers agree about.
    - **Sort order with mixed key types.** `sort_keys=True` raises on a dict with both an int and a str
      key, so the fingerprint function crashes on data the rest of the system handles.
    - **Set and tuple.** Not JSON types. A set serializes in iteration order if coerced to a list, which
      is insertion- and hash-dependent, so the digest changes between runs of the same program.
    - **Defaults.** A field explicitly set to its default and a field absent are different bytes and the
      same meaning, so adding a defaulted field to a schema invalidates every stored digest.

    So canonicalisation has to be explicit about all of it: fixed separators, no ASCII escaping, integral
    floats normalised to ints, non-finite values refused at the boundary, keys stringified before
    sorting, sets sorted, and -- optionally -- fields equal to a declared default omitted, so that adding
    a defaulted field keeps existing digests valid.

Shape:
    canonical(value, *, defaults=None) -> plain JSON-safe structure
    encode(value, *, defaults=None) -> bytes
    digest(value, *, defaults=None) -> "sha256:..."
    NotCanonical

Deliberately not:
    - It does not choose the hash. `digest` returns a prefixed sha256 so the algorithm travels with the
      value; a caller wanting another one encodes and hashes itself.
    - It does not handle arbitrary objects. A dataclass or a model is converted by the caller first,
      because how an object becomes data is a schema decision, not a serialization one.
    - It does not preserve list order *choices*. Lists keep their order, always -- sorting them would
      erase a real difference.
    - It does not make the digest meaningful across schema versions. Omitting defaults covers *adding*
      a defaulted field; a renamed or re-typed field is a new schema and should invalidate digests.

Evidence:
    Failure class 3 (evidence that does not describe what it claims). Drawn from a survey finding
    `sort_keys=True` used directly as a fingerprint, with the note that it "is not a fingerprint" --
    beside a separate finding of non-finite floats reaching a JSON boundary unrefused.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Optional

__all__ = ["NotCanonical", "canonical", "encode", "digest"]


class NotCanonical(ValueError):
    """A value cannot be canonicalised without making an arbitrary choice.

    Raised rather than coerced: every silent coercion here is a digest that disagrees with another
    path's digest for the same data, which is the failure being prevented.
    """


def canonical(value: Any, *, defaults: Optional[Mapping[str, Any]] = None) -> Any:
    """A JSON-safe structure with every ambiguity resolved one way.

    - Mapping keys are stringified and sorted, so mixed key types do not raise.
    - A float equal to an integer becomes that integer, so `1.0` and `1` agree.
    - NaN and the infinities raise: they are not JSON, and no two readers agree about them.
    - A set or frozenset becomes a sorted list, since its iteration order is not stable between runs.
    - Bytes raise. Bytes in a structure meant to be hashed need a declared encoding, and guessing one
      is how two paths disagree.

    `defaults` omits top-level keys whose value equals the given default, so adding a defaulted field to
    a schema keeps existing digests valid. It applies to the top level only, deliberately: a nested
    default table is a schema, and a schema belongs in the caller.
    """
    result = _canonical(value)
    if defaults and isinstance(result, dict):
        canonical_defaults = {str(key): _canonical(item) for key, item in defaults.items()}
        result = {
            key: item
            for key, item in result.items()
            if not (key in canonical_defaults and item == canonical_defaults[key])
        }
    return result


def _canonical(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise NotCanonical(
                f"{value!r} is not representable in JSON; refuse it at the boundary rather than "
                "emitting a token no two readers agree about"
            )
        return int(value) if value == int(value) else value
    if isinstance(value, (bytes, bytearray)):
        raise NotCanonical(
            "bytes in a structure to be hashed need a declared encoding; decode before canonicalising"
        )
    if isinstance(value, Mapping):
        return {
            str(key): _canonical(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (set, frozenset)):
        return sorted((_canonical(item) for item in value), key=repr)
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    raise NotCanonical(f"{type(value).__name__} is not JSON data; convert it in the caller")


def encode(value: Any, *, defaults: Optional[Mapping[str, Any]] = None) -> bytes:
    """The canonical bytes: compact separators, no ASCII escaping, UTF-8.

    Every option that has a default is set explicitly here, because the defaults are the problem -- a
    caller that forgets one produces different bytes for the same data.
    """
    return json.dumps(
        canonical(value, defaults=defaults),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,  # canonical() already sorted; sorting again would re-raise on mixed keys
        allow_nan=False,
    ).encode("utf-8")


def digest(value: Any, *, defaults: Optional[Mapping[str, Any]] = None) -> str:
    """`sha256:<hex>` over the canonical bytes.

    The algorithm travels with the value so a stored digest stays interpretable when the default
    changes -- a bare hex string is a digest whose algorithm is a convention somebody has to remember.
    """
    return "sha256:" + hashlib.sha256(encode(value, defaults=defaults)).hexdigest()
