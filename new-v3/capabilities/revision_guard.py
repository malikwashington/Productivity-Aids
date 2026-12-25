"""Capability: refuse a write built on a revision that is no longer current, so two concurrent
editors cannot silently overwrite each other.

Design problem:
    Two people open the same document, both edit, both save. Last write wins, and the first person's
    change is gone -- with no error, no conflict, and nothing in the audit log distinguishing it from
    a deliberate revert. They discover it days later and cannot prove it happened. This is the lost
    update, and it is the default behaviour of every read-modify-write that does not guard against it.

    It needs no unusual timing. Two tabs, a retried request, a user and a scheduled job, a person and
    an API client: anything that reads, thinks, and writes has a window, and the window is as long as
    the thinking.

    Locking is the wrong instrument for this. A pessimistic lock has to be acquired before the read,
    held across human think-time, and released by a client that may simply close its laptop -- so it
    needs timeouts, and once it has timeouts it has lost updates again, plus a new way to deadlock.
    Optimistic concurrency fits the shape of the problem instead: carry the revision you read, send it
    back with the write, and let the store refuse the write if that is no longer the current revision.
    Nobody waits, nothing is held, and the only cost falls on the rare actual conflict.

    The three details that decide whether it works:

    - **The revision must come back from the client, not be looked up at write time.** Re-reading the
      current revision inside the write and comparing it to itself is a check that always passes. It
      is a surprisingly common implementation, because it looks like the same code.
    - **A conflict must be distinguishable from a missing document.** "Someone else changed this,
      reload and reapply" and "this no longer exists" lead to completely different handling, and
      collapsing both into a generic failure produces clients that retry the unretryable.
    - **A creation is a write at revision zero.** Expressing "create only if absent" as the same
      compare-and-set operation means two concurrent creations cannot both succeed, which is the same
      bug wearing a different name.

Shape:
    Conflict          -- carries .expected and .actual
    Missing
    NO_REVISION       -- what a creation sends as its base
    check(current, expected) -> None               (raises Conflict or Missing)
    next_revision(expected) -> int
    Guarded(revision, value)

Deliberately not:
    - It does not store, read or write. The conditional write itself is the store's -- a database
      predicate, an `If-Match` header, a conditional put -- and this is the rule that sits in front of
      it, usable against any of them.
    - It does not merge, rebase or retry. What to do with a conflict is domain knowledge: re-read and
      reapply, present a diff, or abandon. Automating it here would make silent overwrites possible
      again through the back door.
    - It does not timestamp. A revision counter is used rather than a modification time because two
      writes inside one clock tick are indistinguishable by time, and because clocks move backwards.
    - It does not identify who wrote. The guard is about ordering, not attribution; an audit stream
      alongside it is a different capability.

Evidence:
    Failure class 4 (an automated or concurrent write destroying someone's work). Drawn from a
    valuation store where a settings document "carries a rev counter and is written only if its rev is
    still the one it was read with, so two people saving at once can't silently overwrite each other",
    and where a version, once written, can never be rewritten.
"""
from __future__ import annotations

from typing import Any, NamedTuple, Optional

__all__ = ["Conflict", "Missing", "NO_REVISION", "check", "next_revision", "Guarded"]

#: The base revision a creation sends. Zero rather than None so the comparison is uniform and a
#: create is literally the same operation as an update.
NO_REVISION = 0


class Conflict(Exception):
    """The document moved on since it was read. Re-read, reapply, and write again.

    `.expected` is what the writer had; `.actual` is what the store holds. Both are reported because a
    client that can see the gap can often resolve it without a human -- and a client that cannot at
    least knows this is retryable, which a generic error does not say.
    """

    def __init__(self, expected: Any, actual: Any) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"write was built on revision {expected!r} but the document is now at {actual!r}; "
            "re-read it and reapply the change rather than overwriting"
        )


class Missing(Exception):
    """The document does not exist, but the write expected it to.

    Deliberately not a Conflict: reloading will not help, so a client that treats every failure as
    retryable would spin. Creating it instead is a decision for the caller, not a fallback here.
    """


class Guarded(NamedTuple):
    """A value and the revision it was read at -- what a client holds between read and write."""

    revision: int
    value: Any


def check(current: Optional[int], expected: int) -> None:
    """Allow or refuse a write whose base revision is `expected`, given the store's `current`.

    `current` is None when the document does not exist. Call this **with the revision the client sent
    back**, never with a revision read inside the same write: comparing the current revision to
    itself is a check that cannot fail.

        expected == NO_REVISION, current is None   -> allowed (a creation)
        expected == NO_REVISION, current exists    -> Conflict (someone created it first)
        expected > 0, current is None              -> Missing (it was deleted, or never existed)
        expected > 0, current != expected          -> Conflict (the lost update, prevented)
        expected > 0, current == expected          -> allowed

    Raises ValueError for a negative `expected`, since a revision below zero has no meaning and
    passing one usually indicates an uninitialised field rather than an intent.
    """
    if expected < 0:
        raise ValueError(f"expected revision must not be negative, got {expected}")

    if expected == NO_REVISION:
        if current is not None:
            raise Conflict(expected=NO_REVISION, actual=current)
        return

    if current is None:
        raise Missing(
            f"write expected revision {expected} but the document does not exist; "
            "it was deleted, or the identifier is wrong"
        )
    if current != expected:
        raise Conflict(expected=expected, actual=current)


def next_revision(expected: int) -> int:
    """The revision to store with an accepted write: one past the base it was built on.

    Monotonic and gapless per document, which is what lets a client tell "my write landed" from "my
    write landed and someone else has written since" by comparing numbers rather than contents.
    """
    if expected < 0:
        raise ValueError(f"expected revision must not be negative, got {expected}")
    return expected + 1
