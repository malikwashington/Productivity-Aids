"""Shorten a name within a length budget, or raise -- never clamp to a floor.

Capability
    Produce a filesystem-safe name that fits a declared length budget by
    replacing the middle with a digest of the full name, and raise when the
    budget is too small to hold a name that is still distinct.

Design problem
    A generated name -- a path, a key, an artifact filename -- can exceed what its
    destination accepts.  The usual handling is to truncate, and truncation is
    silently lossy in the way that matters: two long names that share a prefix
    truncate to the same short name.  Whatever consumes them then treats two
    different things as one, and the loss is invisible because both writes
    succeed and the second one wins.

    The second, worse handling is clamping: if the budget is smaller than the
    minimum a distinct name needs, use the minimum anyway.  That turns a
    configuration error into a runtime collision, and it is usually argued for in
    a comment as being deliberate -- "better than failing".  It is not better: the
    failure it avoids is immediate and local, and the collision it creates is
    neither.

    So there are exactly two honest outcomes: a name that fits and is still
    distinct, or an error that says the budget cannot hold one.

Shape
    shorten(name, *, budget, keep=12, digest_length=12, extension="") -> str
    minimum_budget(*, keep, digest_length, extension) -> int

    The shortened form keeps a readable head, a digest of the *whole* original,
    and the extension, so a human can recognise it and two different originals
    cannot collide.

Deliberately not
    Does not clamp, pad, or fall back to a minimum.  Does not truncate without a
    digest.  Does not touch the filesystem or check whether the name is already
    taken -- collision avoidance here is by construction, not by probing.  Does
    not alter a name that already fits, so stable names stay stable.

Evidence
    Failure class 1 (a silent wrong result) and class 2.  Observed as a clamp in
    an evidence fetcher, argued as deliberate in a comment, which made two
    distinct records resolve to one filename.
"""

from __future__ import annotations

import hashlib
import re

SEPARATOR = "-"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: str) -> str:
    return _UNSAFE.sub("_", name).strip("._-") or "unnamed"


def minimum_budget(*, keep: int = 12, digest_length: int = 12, extension: str = "") -> int:
    """The smallest budget that can hold a head, a separator, a digest and a suffix."""
    if keep < 1:
        raise ValueError("keep must be at least 1 so the name stays recognisable")
    if digest_length < 8:
        raise ValueError(
            "a digest shorter than 8 characters does not make a name distinct enough "
            "to be worth the loss of the original"
        )
    return keep + len(SEPARATOR) + digest_length + len(extension)


def shorten(
    name: str,
    *,
    budget: int,
    keep: int = 12,
    digest_length: int = 12,
    extension: str = "",
) -> str:
    """Return a name within ``budget`` characters, or raise.

    A name that already fits is returned unchanged, so stable names stay stable.
    A name that does not is reduced to ``<head>-<digest><extension>``, where the
    digest is over the *whole* original -- which is what keeps two long names
    sharing a prefix distinct.

    Raises ``ValueError`` when the budget cannot hold a distinct name.  There is
    no clamp: the error here is immediate and local, and the collision a clamp
    would create is neither.
    """
    if not name:
        raise ValueError("a name is required")
    if budget < 1:
        raise ValueError("the budget must be at least 1 character")

    cleaned = _safe(name)
    candidate = cleaned if cleaned.endswith(extension) else cleaned + extension

    if len(candidate) <= budget:
        return candidate

    required = minimum_budget(keep=keep, digest_length=digest_length, extension=extension)
    if budget < required:
        raise ValueError(
            "a budget of %d cannot hold a distinct name: %d characters are needed for "
            "a %d-character head, a %d-character digest and the suffix %r. Raising "
            "rather than clamping, because a clamp turns this into a collision "
            "somewhere else" % (budget, required, keep, digest_length, extension)
        )

    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:digest_length]
    head_room = budget - len(SEPARATOR) - digest_length - len(extension)
    head = cleaned[:head_room].rstrip("._-") or cleaned[:head_room]
    shortened = "%s%s%s%s" % (head, SEPARATOR, digest, extension)

    # The construction guarantees this; the assertion documents it as a property
    # rather than a hope.
    if len(shortened) > budget:
        raise ValueError(
            "internal: shortened name is %d characters against a budget of %d"
            % (len(shortened), budget)
        )
    return shortened


def fits(name: str, *, budget: int, extension: str = "") -> bool:
    """Whether the name already fits, without shortening it."""
    cleaned = _safe(name)
    candidate = cleaned if cleaned.endswith(extension) else cleaned + extension
    return len(candidate) <= budget
