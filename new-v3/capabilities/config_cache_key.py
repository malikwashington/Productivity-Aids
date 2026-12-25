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
    key(contract, *, identifying=(), prefix="") -> str
    explain(contract, *, identifying=()) -> {field: contribution}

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

import hashlib
import json
from typing import Any, Iterable, Mapping, Tuple

MASK = "#"


def _canonical(value: Any) -> str:
    """A stable text form for any JSON-shaped value.

    Sorted keys and no insignificant whitespace, so two equal contracts built in
    different orders produce the same key.
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


def _digest(text: str, length: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def explain(
    contract: Mapping[str, Any], *, identifying: Iterable[str] = ()
) -> Mapping[str, str]:
    """What each field contributes to the key.

    Identifying fields contribute a digest; every other field contributes its
    canonical text.  Useful for showing that a setting was included without
    showing what it was.
    """
    sensitive = frozenset(identifying)
    contributions = {}
    for field in sorted(contract):
        canonical = _canonical(contract[field])
        if field in sensitive:
            contributions[field] = "%s%s" % (MASK, _digest(canonical))
        else:
            contributions[field] = canonical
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
    if not contract:
        raise ValueError(
            "the contract is empty; a key over no settings is invalidated by no "
            "configuration change"
        )
    if length < 8:
        raise ValueError("the key length must be at least 8 characters")

    missing = sorted(set(identifying) - set(contract))
    if missing:
        raise ValueError(
            "identifying field(s) %s are not in the contract; a field named as "
            "identifying and then absent means the key is not what the caller thinks"
            % ", ".join(missing)
        )

    contributions = explain(contract, identifying=identifying)
    body = "\n".join("%s=%s" % (field, contributions[field]) for field in sorted(contributions))
    digest = _digest(body, length)
    return "%s%s" % (prefix, digest) if prefix else digest


def differs(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    identifying: Iterable[str] = (),
) -> Tuple[str, ...]:
    """The fields that differ between two contracts, for explaining a cache miss.

    Identifying fields are reported by name only; their values are not shown.
    """
    sensitive = frozenset(identifying)
    changed = []
    for field in sorted(set(left) | set(right)):
        if _canonical(left.get(field)) != _canonical(right.get(field)):
            if field in sensitive:
                changed.append("%s (identifying; values not shown)" % field)
            else:
                changed.append(
                    "%s: %s -> %s"
                    % (field, _canonical(left.get(field)), _canonical(right.get(field)))
                )
    return tuple(changed)
