"""A byte-stable canonical form for a structure, because `sort_keys=True` is not a
fingerprint.

Design problem:
    Hashing a structure to detect change is routine, and `json.dumps(obj, sort_keys=True)` is the usual
    way. It is not stable, and every way it fails produces a digest that changes when the data did not --
    which trains everyone to ignore the alarm.

    - **Separators.** The default is `", "` and `": "`. One caller omits `separators=(",", ":")` and the
      same object hashes differently in two places.
    - **Non-ASCII.** `ensure_ascii` defaults to True, so a name with an accent becomes `\\u00e9` in one
      path and the literal byte in another the moment somebody passes `ensure_ascii=False`.
    - **Floats.** `1.0` versus `1` is a different digest for an arithmetically identical value, and
      whether that is right depends on the caller: for a contract the type is part of the value, for a
      measured quantity it is not. Worse, `float("nan")` serializes to the literal `NaN`, which is not
      JSON and which no two readers agree about.
    - **Sort order with mixed key types.** `sort_keys=True` raises on a dict with both an int and a str
      key, so the fingerprint function crashes on data the rest of the system handles.
    - **Set and tuple.** Not JSON types. A set serializes in iteration order if coerced to a list, which
      is insertion- and hash-dependent, so the digest changes between runs of the same program.
    - **Defaults.** A field explicitly set to its default and a field absent are different bytes and the
      same meaning, so adding a defaulted field to a schema invalidates every stored digest.

    So canonicalisation has to be explicit about all of it: fixed separators, no ASCII escaping, an
    integral float kept apart from the int unless the caller asks otherwise, non-finite values refused
    at the boundary, keys stringified before sorting, sets sorted, and -- optionally -- fields equal to a
    declared default omitted, so that adding a defaulted field keeps existing digests valid.

    Integral floats: by default `1.0` encodes as `1.0` and `1` as `1`, so they digest differently,
    because a contract value's type is part of the value (Malik, 2026-12-26; new-v3's review_hash kept
    them apart for the same reason). A float's text is `float.__repr__`, the shortest repr that round
    trips, which is the same on every supported Python. `unify_numbers=True` reads an integral float
    as the int instead -- values and mapping keys, at every depth -- for a caller whose numbers are
    quantities rather than declared values. Without an integral float in the input, the flag changes
    no byte.

Shape:
    canonical(value, *, defaults=None, drop=(), unify_numbers=False) -> plain JSON-safe structure
    encode(value, *, defaults=None, drop=(), unify_numbers=False) -> bytes
    digest(value, *, defaults=None, drop=(), algorithm="sha256", unify_numbers=False) -> "sha256:<hex>"
    bytes_digest(data, *, algorithm="sha256") -> "sha256:<hex>"
    file_digest(path, *, algorithm="sha256", chunk=65536) -> "sha256:<hex>"   same value as bytes_digest of the file, in constant memory
    encode_parts(parts) -> bytes                  one unambiguous encoding of a tuple of scalars (no floats)
    parts_digest(parts, *, algorithm="sha256", length=None) -> "sha256:<hex>"
    escape_join(parts, *, sep, escape="\\") -> str  for a format SQL has to reproduce
    NotCanonical (ground_rules.errors)

Changes from new-v3's canonical_json (they change its digests; it had no consumers):
    - Two keys that stringify alike raise NotCanonical instead of one silently winning (b1 D3).
    - A default is omitted only when its type matches too, so True never matches a default of 1 (b1 D3).
    - Sets sort by each element's encoded bytes, not by repr, so the order depends on the bytes alone.
    - A mapping key must be a str, int, finite float, bool or None; str() of anything else can follow
      the hash seed.
    - `drop` removes cosmetic keys at any depth.
    - An integral float stays a float unless `unify_numbers=True` (X1); canonical_json always unified.
    - Every input problem is an InputError (b2 D28), including an int of more than 4300 digits
      (the kit's limit, the same on every interpreter).

Deliberately not:
    - It does not hide the hash. Every digest is prefixed with its algorithm, so the algorithm travels
      with the value.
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
import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any, Iterable, Optional, Sequence

from .errors import InputError, NotCanonical
from .require import require_count, require_nonempty, require_sequence_not_str

__all__ = ["NotCanonical", "canonical", "encode", "digest", "bytes_digest", "file_digest", "encode_parts", "parts_digest",
           "escape_join"]


def canonical(value: Any, *, defaults: Optional[Mapping] = None, drop: Iterable[str] = (),
              unify_numbers: bool = False) -> Any:
    """A JSON-safe structure with every ambiguity resolved one way.

    - Mapping keys are stringified and sorted, so mixed key types do not raise; two keys that
      stringify alike raise, because keeping either would be a choice.
    - A float stays a float, so `1.0` and `1` differ: a contract value's type is part of the value.
      With `unify_numbers=True` a float equal to an integer becomes that integer, in values and in
      mapping keys, so `1.0` and `1` agree.
    - NaN and the infinities raise: they are not JSON, and no two readers agree about them.
    - A set or frozenset becomes a list sorted by each element's encoded bytes.
    - Bytes raise. Bytes in a structure meant to be hashed need a declared encoding, and guessing one
      is how two paths disagree.
    - Keys named in `drop` are removed at any depth.

    `defaults` omits top-level keys whose value equals the given default and has its type, so adding
    a defaulted field to a schema keeps existing digests valid (so a default of 1 omits 1.0 only under
    `unify_numbers=True`). It applies to the top level only,
    deliberately: a nested default table is a schema, and a schema belongs in the caller.
    """
    dropped = frozenset(str(key) for key in require_sequence_not_str(drop, what="drop"))
    unify = _flag(unify_numbers)
    result = _canonical(value, dropped, unify)
    if defaults is not None and not isinstance(defaults, Mapping):
        raise InputError("defaults must be a mapping, not %s" % type(defaults).__name__)
    if defaults and isinstance(result, dict):
        canonical_defaults = _canonical(defaults, dropped, unify)
        result = {
            key: item
            for key, item in result.items()
            if not (key in canonical_defaults and type(item) is type(canonical_defaults[key])
                    and item == canonical_defaults[key])
        }
    return result


def _flag(unify_numbers: Any) -> bool:
    if not isinstance(unify_numbers, bool):
        raise InputError("unify_numbers must be True or False, not %r" % (unify_numbers,))
    return unify_numbers


def _key(key: Any, unify: bool) -> str:
    if isinstance(key, float):
        if not math.isfinite(key):
            raise NotCanonical("mapping key %r is not representable in JSON" % key)
        if unify and key == int(key):
            return str(int(key))
    if isinstance(key, int):
        _int_ok(key, "mapping key")
    if key is None or isinstance(key, (str, int, float)):
        return str(key)
    raise NotCanonical(
        "mapping key of type %s has no stable string form; use a str, int, float, bool or None key"
        % type(key).__name__)


MAX_INT_DIGITS = 4300
_INT_LIMIT = 10 ** MAX_INT_DIGITS


def _int_ok(number: int, what: str = "int") -> int:
    """Refuse an int of more than MAX_INT_DIGITS digits. The limit is the kit's own: the
    interpreter's int-to-str limit exists only on 3.9.14+/3.10.7+, so relying on it would make the
    same input digest on one Python and be refused on another."""
    if not isinstance(number, bool) and abs(number) >= _INT_LIMIT:
        raise NotCanonical("%s is longer than %d digits" % (what, MAX_INT_DIGITS))
    return number


def _canonical(value: Any, dropped: frozenset, unify: bool) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return _int_ok(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise NotCanonical(
                f"{value!r} is not representable in JSON; refuse it at the boundary rather than "
                "emitting a token no two readers agree about"
            )
        return int(value) if unify and value == int(value) else value
    if isinstance(value, (bytes, bytearray)):
        raise NotCanonical(
            "bytes in a structure to be hashed need a declared encoding; decode before canonicalising"
        )
    if isinstance(value, Mapping):
        out = {}
        for key, item in value.items():
            name = _key(key, unify)
            if name in dropped:
                continue
            if name in out:
                raise NotCanonical("two keys stringify to %r; keeping either one would be a choice" % name)
            out[name] = _canonical(item, dropped, unify)
        return {name: out[name] for name in sorted(out)}
    if isinstance(value, (set, frozenset)):
        return sorted((_canonical(item, dropped, unify) for item in value), key=_dump)
    if isinstance(value, (list, tuple)):
        return [_canonical(item, dropped, unify) for item in value]
    raise NotCanonical(f"{type(value).__name__} is not JSON data; convert it in the caller")


def _dump(plain: Any) -> bytes:
    """The bytes of an already canonical structure."""
    try:
        return json.dumps(
            plain,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=False,  # canonical() already sorted; sorting again would re-raise on mixed keys
            allow_nan=False,
        ).encode("utf-8")
    except (ValueError, UnicodeEncodeError) as exc:  # an int too long to print, a lone surrogate
        raise NotCanonical("no canonical bytes: %s" % exc)


def encode(value: Any, *, defaults: Optional[Mapping] = None, drop: Iterable[str] = (),
           unify_numbers: bool = False) -> bytes:
    """The canonical bytes: compact separators, no ASCII escaping, UTF-8, a float as its shortest
    round-trip repr (`1.0` stays `1.0` unless `unify_numbers=True`).

    Every option that has a default is set explicitly here, because the defaults are the problem -- a
    caller that forgets one produces different bytes for the same data.
    """
    return _dump(canonical(value, defaults=defaults, drop=drop, unify_numbers=unify_numbers))


def _hasher(algorithm: str):
    if not isinstance(algorithm, str) or algorithm.startswith("shake_"):
        raise InputError("algorithm must name a fixed-length hashlib algorithm, not %r" % (algorithm,))
    try:
        return hashlib.new(algorithm)
    except (ValueError, TypeError) as exc:
        raise InputError("unknown hash algorithm %r: %s" % (algorithm, exc))


def bytes_digest(data: bytes, *, algorithm: str = "sha256") -> str:
    """`<algorithm>:<hex>` over raw bytes."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise InputError("bytes_digest takes bytes, not %s" % type(data).__name__)
    hasher = _hasher(algorithm)
    hasher.update(data)
    return "%s:%s" % (algorithm, hasher.hexdigest())


def file_digest(path: Any, *, algorithm: str = "sha256", chunk: int = 65536) -> str:
    """`<algorithm>:<hex>` of a file, read `chunk` bytes at a time.

    The value is the one `bytes_digest` gives for the file's whole content, so a large artifact costs
    constant memory and the two forms agree. An unreadable path is an InputError.
    """
    size = require_count(chunk, what="chunk", minimum=1)
    hasher = _hasher(algorithm)
    try:
        with open(path, "rb") as handle:
            while True:
                block = handle.read(size)
                if not block:
                    break
                hasher.update(block)
    except (OSError, TypeError, ValueError) as exc:
        raise InputError("cannot read %r: %s" % (path, getattr(exc, "strerror", None) or exc))
    return "%s:%s" % (algorithm, hasher.hexdigest())


def digest(value: Any, *, defaults: Optional[Mapping] = None, drop: Iterable[str] = (),
           algorithm: str = "sha256", unify_numbers: bool = False) -> str:
    """`<algorithm>:<hex>` over the canonical bytes.

    The algorithm travels with the value so a stored digest stays interpretable when the default
    changes -- a bare hex string is a digest whose algorithm is a convention somebody has to remember.
    `1.0` and `1` digest differently unless `unify_numbers=True`.
    """
    return bytes_digest(encode(value, defaults=defaults, drop=drop, unify_numbers=unify_numbers),
                        algorithm=algorithm)


def encode_parts(parts: Sequence[object]) -> bytes:
    """Each part as a type tag (n, b, i, s), its byte length, ":" and its UTF-8 bytes.

    Only None, bool, int and str are allowed. The tag keeps None from "" and True from 1, and the
    length means no separator character inside a part can be mistaken for a boundary. A float is
    refused, integral or not, so there is no number to unify and no `unify_numbers` flag here.
    """
    out = []
    for index, part in enumerate(require_sequence_not_str(parts, what="parts")):
        if part is None:
            tag, payload = b"n", b""
        elif isinstance(part, bool):
            tag, payload = b"b", b"1" if part else b"0"
        elif isinstance(part, int):
            tag, payload = b"i", _int_bytes(part)
        elif isinstance(part, str):
            try:
                tag, payload = b"s", part.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise NotCanonical("part %d is not encodable as UTF-8: %s" % (index, exc))
        else:
            raise NotCanonical("part %d is a %s; parts are None, bool, int or str" % (index, type(part).__name__))
        out.append(tag + str(len(payload)).encode("ascii") + b":" + payload)
    return b"".join(out)


def _int_bytes(number: int) -> bytes:
    _int_ok(number, "int part")
    try:
        return str(number).encode("ascii")
    except ValueError as exc:  # longer than sys.get_int_max_str_digits()
        raise NotCanonical("int part is too long to print: %s" % exc)


def parts_digest(parts: Sequence[object], *, algorithm: str = "sha256", length: Optional[int] = None) -> str:
    """`<algorithm>:<hex>` over encode_parts(parts); `length` keeps that many hex characters."""
    full = bytes_digest(encode_parts(parts), algorithm=algorithm)
    if length is None:
        return full
    prefix, hex_part = full.split(":", 1)
    keep = require_count(length, what="length", minimum=1)
    if keep > len(hex_part):
        raise InputError("length %d is longer than the %d-character %s digest" % (keep, len(hex_part), prefix))
    return "%s:%s" % (prefix, hex_part[:keep])


def escape_join(parts: Sequence[str], *, sep: str, escape: str = "\\") -> str:
    """Join strs with `sep` after escaping `escape` and then `sep` inside each part.

    For formats that SQL has to reproduce, where encode_parts is not available. `sep` and `escape`
    are single, different characters; parts are strs; at least one part is required, so that no
    input joins to the same text as the empty list.
    """
    for name, char in (("sep", sep), ("escape", escape)):
        if not isinstance(char, str) or len(char) != 1:
            raise InputError("%s must be a single character, not %r" % (name, char))
    if sep == escape:
        raise InputError("sep and escape must differ, both are %r" % sep)
    found = require_nonempty(parts, what="parts")
    for index, part in enumerate(found):
        if not isinstance(part, str):
            raise InputError("part %d is a %s; escape_join takes strs" % (index, type(part).__name__))
    return sep.join(part.replace(escape, escape + escape).replace(sep, escape + sep) for part in found)
