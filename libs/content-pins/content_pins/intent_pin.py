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

import re
from typing import Any, Dict, List, Mapping, NamedTuple, Sequence, Tuple

from ground_rules import canonical as _canonical
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.verdict import FAIL, PASS
from ground_rules.require import require_sequence_not_str

__all__ = ["DEFAULT_PLACEHOLDERS", "MASKED", "SAME", "DIFFERS", "VERDICT_OF", "Difference", "path_key", "shape", "shape_hash",
           "differences", "assert_same_shape"]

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
SAME = "no-differences"
DIFFERS = "differences"
# MASKED is a kind token, not a verdict state.
STATES = (SAME, DIFFERS)
VERDICT_OF = {SAME: PASS, DIFFERS: FAIL}


class Difference(NamedTuple):
    path: str
    left: Any
    right: Any
    detail: str


# A path step is ("key", k) for a mapping key or ("index", n) for a list element.
Step = Tuple[str, Any]


def path_key(steps: Sequence[Step]) -> str:
    """The shape key for a path: each step's tag and value, through encode_parts."""
    parts: List[Any] = []
    for step in require_sequence_not_str(steps, what="steps"):
        if not (isinstance(step, tuple) and len(step) == 2 and step[0] in ("key", "index")):
            raise InputError("a step is ('key', name) or ('index', n), not %.80r" % (step,))
        parts.extend(step)
    return _canonical.encode_parts(parts).decode("utf-8")


def _display(steps: Sequence[Step]) -> str:
    if not steps:
        return "$"
    out = ""
    for tag, value in steps:
        if tag == "index":
            out = "%s[%d]" % (out or "$", value)
        else:
            out = "%s.%s" % (out, value) if out else str(value)
    return out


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


def _walk(value: Any, steps: Tuple[Step, ...], matchers, into: Dict[str, Tuple[Tuple[Step, ...], str]]) -> None:
    key = path_key(steps)
    if isinstance(value, Mapping):
        into[key] = (steps, "map")
        for name in sorted(value, key=lambda item: (type(item).__name__, str(item))):
            _walk(value[name], steps + (("key", name),), matchers, into)
    elif isinstance(value, (list, tuple)):
        into[key] = (steps, "list")
        for index, item in enumerate(value):
            _walk(item, steps + (("index", index),), matchers, into)
    else:
        into[key] = (steps, _kind(value, matchers))


def _matchers(placeholders: Sequence[str]) -> List[Any]:
    out = []
    for pattern in require_sequence_not_str(placeholders, what="placeholders"):
        if not isinstance(pattern, str):
            raise InputError("a placeholder is a regular expression str, not %s" % type(pattern).__name__)
        try:
            out.append(re.compile(pattern))
        except re.error as exc:
            raise InputError("placeholder %r is not a regular expression: %s" % (pattern, exc))
    return out


def _paths(value: Any, placeholders: Sequence[str]) -> Dict[str, Tuple[Tuple[Step, ...], str]]:
    into: Dict[str, Tuple[Tuple[Step, ...], str]] = {}
    _walk(value, (), _matchers(placeholders), into)
    return into


def shape(
    value: Any, *, placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS
) -> Dict[str, str]:
    """Reduce a structure to path -> kind, with placeholder scalars masked.

    The keys are `path_key` strings, which are unambiguous but not meant to be read; the root is the
    empty string.
    """
    return {key: kind for key, (_, kind) in _paths(value, placeholders).items()}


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
    parts: List[Any] = []
    for path in sorted(reduced):
        parts.extend((path, reduced[path]))
    return _canonical.parts_digest(parts)


def differences(
    left: Any,
    right: Any,
    *,
    placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS,
) -> List[Difference]:
    """Report every path where the two shapes disagree.

    A masked scalar on either side matches any scalar kind on the other, which is
    the whole relation this capability adds.  It does not match a map or a list:
    a placeholder standing where a structure should be is a shape change.
    """
    left_paths = _paths(left, placeholders)
    right_paths = _paths(right, placeholders)
    found: List[Difference] = []
    structural = {"map", "list"}
    for key in sorted(set(left_paths) | set(right_paths)):
        if key not in left_paths:
            steps, kind = right_paths[key]
            found.append(Difference(_display(steps), None, kind, "present on the right only"))
            continue
        if key not in right_paths:
            steps, kind = left_paths[key]
            found.append(Difference(_display(steps), kind, None, "present on the left only"))
            continue
        steps, a = left_paths[key]
        b = right_paths[key][1]
        if a == b:
            continue
        if MASKED in (a, b) and a not in structural and b not in structural:
            continue  # a placeholder compares equal to any scalar
        found.append(Difference(_display(steps), a, b, "the left is %s and the right is %s" % (a, b)))
    return found


def assert_same_shape(
    left: Any,
    right: Any,
    *,
    placeholders: Sequence[str] = DEFAULT_PLACEHOLDERS,
) -> None:
    """Raise Unsatisfied when the two structures do not share a shape; `.result` is the differences."""
    found = differences(left, right, placeholders=placeholders)
    if found:
        lines = "\n".join("  %s: %s" % (d.path, d.detail) for d in found)
        raise Unsatisfied("shapes differ at %d key path(s):\n%s" % (len(found), lines), result=found)
