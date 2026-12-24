"""Prove two copies share a shape while their values legitimately differ.

Capability
    Reduce a nested structure to its shape -- key paths and scalar kinds, with
    placeholder-shaped scalars masked -- so an in-repo record of intent can be
    proved structurally identical to a deployed copy whose values differ.

Design problem
    A file is kept in the repository as the record of what was intended, and a
    copy of it runs somewhere.  They must stay the same *shape* while their
    values differ on purpose: one carries a placeholder where the other carries
    a real endpoint, one is redacted, one has environment-specific numbers.

    Byte-identity is the only relation a drift check usually asserts, and it
    cannot express this.  So the check is either switched off -- and then the
    shapes diverge unnoticed, which is how a deployed copy ends up with a field
    the record never had -- or the record is kept unredacted so the bytes match,
    which puts the real values in the repository.

    Strict structural comparison gets closer but still fails, because a redacted
    original and its deployed copy differ at every masked leaf.  The missing
    piece is one masking rule: a scalar whose text matches a declared placeholder
    shape compares equal to any scalar of the same kind.

Shape
    shape(value, *, placeholders=DEFAULT_PLACEHOLDERS) -> dict
    shape_hash(value, ...) -> str
    differences(left, right, ...) -> [Difference]

    A shape is a mapping of dotted key path to a kind token.  Sequences carry
    their element shapes by index, because losing an element from a list is a
    shape change.  Differences are reported by key path with the kind on each
    side, so the message names the field.

Deliberately not
    Does not compare values -- that is the point, and a caller who needs value
    equality wants a digest instead.  Does not mask by key name: masking "every
    field called password" means a field that stopped being a password is still
    masked.  Does not sort sequence elements -- reordering is a shape change when
    order carries meaning, and the caller canonicalises if it does not.  Does no
    I/O.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 6
    (trusting a channel that does not carry the guarantee).  Observed where a
    byte-identity drift check was disabled because the in-repo copy was redacted,
    after which the deployed copy grew two fields nobody reviewed.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Mapping, NamedTuple, Sequence, Tuple

# A scalar whose text matches one of these is a placeholder and compares equal to
# any scalar of the same kind.
DEFAULT_PLACEHOLDERS: Tuple[str, ...] = (
    r"^<[^<>]+>$",  # <placeholder>
    r"^\{\{[^{}]+\}\}$",  # {{placeholder}}
    r"^\$\{[^{}]+\}$",  # ${placeholder}
    r"^\*{3,}$",  # ***
    r"^REDACTED$",
    r"^(?:x|X){4,}$",
)

MASKED = "masked"


class Difference(NamedTuple):
    path: str
    left: Any
    right: Any
    detail: str


def _kind(value: Any, matchers: Sequence[Any]) -> str:
    if isinstance(value, str):
        for matcher in matchers:
            if matcher.match(value):
                return MASKED
        return "str"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if value is None:
        return "null"
    return type(value).__name__


def _walk(value: Any, prefix: str, matchers, into: Dict[str, str]) -> None:
    if isinstance(value, Mapping):
        into[prefix or "$"] = "map"
        for key in sorted(value, key=str):
            child = "%s.%s" % (prefix, key) if prefix else str(key)
            _walk(value[key], child, matchers, into)
    elif isinstance(value, (list, tuple)):
        into[prefix or "$"] = "list"
        for index, item in enumerate(value):
            _walk(item, "%s[%d]" % (prefix or "$", index), matchers, into)
    else:
        into[prefix or "$"] = _kind(value, matchers)


def shape(
    value: Any, *, placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS
) -> Dict[str, str]:
    """Reduce a structure to key path -> kind, with placeholder scalars masked."""
    matchers = [re.compile(pattern) for pattern in placeholders]
    into: Dict[str, str] = {}
    _walk(value, "", matchers, into)
    return into


def shape_hash(
    value: Any,
    *,
    placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS,
    collapse_scalars: bool = False,
) -> str:
    """A stable digest of the shape, for pinning in a test or a record.

    Two different jobs need two different digests, and conflating them is a trap:

      * ``collapse_scalars=False`` (the default) keeps each scalar kind, so the
        digest pins **one copy's own shape over time**.  It will *not* match
        across a masked original and its filled copy, because ``masked`` and
        ``str`` are different tokens -- a digest is an equality, and the masking
        rule is an equivalence, which no single digest can carry.
      * ``collapse_scalars=True`` reduces every scalar to one token, so the
        digest **does** match across copies.  The cost is that it no longer
        notices a field that changed from a number to a string.

    For cross-copy comparison that keeps the kinds, use ``differences``.
    """
    reduced = shape(value, placeholders=placeholders)
    if collapse_scalars:
        reduced = {
            path: kind if kind in ("map", "list") else "scalar"
            for path, kind in reduced.items()
        }
    body = "\n".join("%s=%s" % (path, reduced[path]) for path in sorted(reduced))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def differences(
    left: Any,
    right: Any,
    *,
    placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS,
) -> List[Difference]:
    """Report every key path where the two shapes disagree.

    A masked scalar on either side matches any scalar kind on the other, which is
    the whole relation this capability adds.  It does not match a map or a list:
    a placeholder standing where a structure should be is a shape change.
    """
    left_shape = shape(left, placeholders=placeholders)
    right_shape = shape(right, placeholders=placeholders)

    found: List[Difference] = []
    structural = {"map", "list"}

    for path in sorted(set(left_shape) | set(right_shape)):
        in_left = path in left_shape
        in_right = path in right_shape
        if not in_left:
            found.append(
                Difference(path, None, right_shape[path], "present on the right only")
            )
            continue
        if not in_right:
            found.append(
                Difference(path, left_shape[path], None, "present on the left only")
            )
            continue

        a, b = left_shape[path], right_shape[path]
        if a == b:
            continue
        if MASKED in (a, b) and a not in structural and b not in structural:
            continue  # a placeholder compares equal to any scalar
        found.append(
            Difference(
                path,
                a,
                b,
                "the left is %s and the right is %s" % (a, b),
            )
        )

    return found


def assert_same_shape(
    left: Any,
    right: Any,
    *,
    placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS,
) -> None:
    """Raise when the two structures do not share a shape."""
    found = differences(left, right, placeholders=placeholders)
    if found:
        lines = "\n".join("  %s: %s" % (d.path, d.detail) for d in found)
        raise ValueError("shapes differ at %d key path(s):\n%s" % (len(found), lines))
