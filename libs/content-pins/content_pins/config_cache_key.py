"""Hash the whole resolved contract into a cache key, with identifiers hashed too.

Capability
    Build a cache key from every setting that affects the result, so a
    configuration change invalidates the cache; identifying values are folded in
    as digests rather than as text, so no identifier appears in the key.

Design problem
    A cache key is built from the obvious inputs -- the query, the date range, the
    entity -- and not from the configuration that shaped the result.  Change a
    threshold, a rounding mode, a filter, a model version, and the cache serves
    the old answer under a key that is still correct about everything it includes.
    The bug reproduces only on a cold cache, which makes it nearly undebuggable:
    the fix "works" locally and does nothing in production.

    Including the configuration introduces a second problem, which is why this is
    one capability rather than two.  Keys are visible -- in logs, in metrics, in
    filenames, in support tickets -- and settings carry identifiers: an account
    number, a tenant name, a region, a path containing a person's name.  A key
    built by concatenating the resolved settings publishes all of them, durably,
    in places with weaker access controls than the data.

    Digesting the identifying values individually keeps the key sensitive to them
    without disclosing them, which is what lets the whole contract go in.

Shape
    key(contract, *, identifying=(), prefix="", length=32) -> str
    explain(contract, *, identifying=()) -> {field: contribution}
    differs(left, right, *, identifying=()) -> (description, ...)

    Every value is put in canonical form by `ground_rules.canonical` and every digest goes through it,
    so a set-valued setting gives the same key in every process (b1 D8).

Deliberately not
    Does not store or look up anything -- it computes the key.  Does not omit a
    setting on the grounds that it "shouldn't matter": the whole contract goes
    in, because deciding what matters is the mistake.  Does not put an
    identifying value in the key text.  Does not hash the *data*.

Evidence
    Failure class 1 (silent wrong result) and class 4.  Observed where a cache
    key omitted the configuration that produced the result, and where a key built
    from resolved settings carried an account identifier into log lines.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Iterable, Tuple

from ground_rules import canonical as _canonical
from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_count, require_names

__all__ = ["MASK", "key", "explain", "differs"]

MASK = "#"
# MASK is a prefix, not a verdict state.
STATES = ()

_MAX_LENGTH = 64  # hex characters in a sha256 digest


def _text(value: Any) -> str:
    """The canonical text of a value: sorted keys, sorted sets, compact, UTF-8 characters."""
    return _canonical.encode(value).decode("utf-8")


def _digest(text: str, length: int = 16) -> str:
    return _canonical.bytes_digest(text.encode("utf-8")).split(":", 1)[1][:length]


def _fields(contract: Any, what: str) -> dict:
    if not isinstance(contract, Mapping):
        raise InputError("%s must be a mapping of setting to value, not %s" % (what, type(contract).__name__))
    return _canonical.canonical(contract)


def explain(
    contract: Mapping[str, Any], *, identifying: Iterable[str] = ()
) -> Mapping[str, str]:
    """What each field contributes to the key.

    Identifying fields contribute a digest; every other field contributes its
    canonical text.  Useful for showing that a setting was included without
    showing what it was.
    """
    fields = _fields(contract, "contract")
    if not fields:
        raise EmptyInput("the contract is empty; there is nothing to explain")
    sensitive = frozenset(require_names(identifying, what="identifying", allow_empty=True))
    contributions = {}
    for field in fields:
        text = _text(fields[field])
        contributions[field] = "%s%s" % (MASK, _digest(text)) if field in sensitive else text
    return contributions


def key(
    contract: Mapping[str, Any],
    *,
    identifying: Iterable[str] = (),
    prefix: str = "",
    length: int = 32,
) -> str:
    """Build the cache key from the whole resolved contract.

    Every field goes in.  Leaving one out because it "shouldn't matter" is the
    mistake this exists to prevent -- the bug it produces reproduces only on a
    cold cache.
    """
    fields = _fields(contract, "contract")
    if not fields:
        raise EmptyInput(
            "the contract is empty; a key over no settings is invalidated by no "
            "configuration change"
        )
    length = require_count(length, what="length", minimum=8)
    if length > _MAX_LENGTH:
        raise InputError("the key length must be at most %d characters, got %d" % (_MAX_LENGTH, length))
    if not isinstance(prefix, str):
        raise InputError("prefix must be a str, not %s" % type(prefix).__name__)

    sensitive = require_names(identifying, what="identifying", allow_empty=True)
    missing = sorted(set(sensitive) - set(fields))
    if missing:
        raise InputError(
            "identifying field(s) %s are not in the contract; a field named as "
            "identifying and then absent means the key is not what the caller thinks"
            % ", ".join(missing)
        )

    contributions = explain(contract, identifying=sensitive)
    body = "\n".join("%s=%s" % (field, contributions[field]) for field in sorted(contributions))
    return "%s%s" % (prefix, _digest(body, length))


def differs(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    identifying: Iterable[str] = (),
) -> Tuple[str, ...]:
    """The fields that differ between two contracts, for explaining a cache miss.

    Identifying fields are reported by name only; their values are not shown.
    """
    left_fields = _fields(left, "left")
    right_fields = _fields(right, "right")
    sensitive = frozenset(require_names(identifying, what="identifying", allow_empty=True))
    changed = []
    for field in sorted(set(left_fields) | set(right_fields)):
        was = _text(left_fields.get(field))
        now = _text(right_fields.get(field))
        if was != now:
            if field in sensitive:
                changed.append("%s (identifying; values not shown)" % field)
            else:
                changed.append("%s: %s -> %s" % (field, was, now))
    return tuple(changed)
