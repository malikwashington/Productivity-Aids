"""Capability: make a half-written or refused version invisible, by letting readers follow one
pointer instead of looking for the newest thing.

Design problem:
    A job writes a new version of a dataset -- a dated folder, a numbered run, a snapshot key -- and
    readers want the latest. If "latest" means *whatever is newest in the listing*, every reader
    races every writer, and the failure is silent on both sides:

    - A reader arriving mid-write sees a version whose files are partly there. Nothing errors: a
      listing is a listing, and a partial folder looks exactly like a complete one with fewer files.
      The reader reports a sudden drop that nobody can reproduce afterwards, because by then the
      write finished.
    - A run that was *refused* -- it failed its own sanity gate and was never meant to ship -- is
      still newest in the listing. Refusing to publish accomplishes nothing if publication is defined
      as "the files exist".
    - Two readers at slightly different moments disagree, so a number in one report never matches the
      same number in another, and the investigation goes looking for a bug in the arithmetic.

    One pointer fixes all three, and nothing else does. Content is written at an immutable, versioned
    key. The pointer is a single small object naming the newest version that is complete and
    accepted. Readers resolve the pointer first and never read past it. A write in progress is
    invisible because the pointer does not name it yet; a refused run is invisible because the
    pointer never will.

    The pointer must also only move forward. A job that re-runs an older date, or a restated history
    backfilling last month, must not drag the public view backwards -- readers who already saw a
    later version would see it vanish, which is worse than staleness because it is not detectable as
    staleness.

Shape:
    Pointer(version, updated_at)
    advance(pointer, to, *, now) -> Pointer        -- forward only; raises on a backward move
    visible(pointer, version) -> bool
    newest_visible(pointer, available) -> version | None

    `version` is anything ordered and comparable: a date, an integer run number, a zero-padded
    string. Compare dates as dates, not as strings, unless the strings are fixed-width ISO.

Deliberately not:
    - It does not write, read or list anything. Where the pointer lives -- an object key, a table row,
      a tag -- and how its update is made atomic are the caller's; that atomicity is the one guarantee
      this capability assumes rather than provides.
    - It does not verify that the version it names is actually complete. Deciding completeness is the
      writer's job, done before advancing; this enforces only that nothing is visible until the
      pointer moves.
    - It does not garbage-collect superseded versions. Keeping them is what makes a restatement
      auditable, and deletion needs a retention policy this has no business holding.
    - It does not provide rollback. Moving the pointer backwards is sometimes genuinely wanted, but it
      is an incident action with its own review, not an API call -- so it is refused here and done
      deliberately elsewhere.

Evidence:
    Failure class 3 (a published artifact that does not describe what actually shipped). Drawn from a
    weekly reporting bucket whose `current.json` names the newest published week, where "a reader
    never reads a week later than its as_of, so a week half-written or refused stays out of sight",
    and which pairs with a sanity gate that can refuse a week outright.
"""
from __future__ import annotations

from typing import Any, Iterable, NamedTuple, Optional

__all__ = ["Pointer", "BackwardMove", "advance", "visible", "newest_visible"]


class BackwardMove(ValueError):
    """The pointer was asked to name a version at or before the one it already names.

    Refused rather than ignored: silently keeping the old value would let a backfill job report
    success while publishing nothing, and silently accepting the new one would make data already seen
    by readers disappear.
    """


class Pointer(NamedTuple):
    """The newest version that is complete and accepted, and when that was decided."""

    version: Any
    updated_at: Any = None


def advance(pointer: Optional[Pointer], to: Any, *, now: Any = None) -> Pointer:
    """Return a pointer naming `to`, provided that is strictly ahead of the current one.

    `pointer` is None before anything has been published. `now` is supplied by the caller rather than
    read from a clock here, both so the behaviour is testable and so the timestamp matches whatever
    the surrounding run already recorded -- two different clock reads for one publication is how an
    artifact ends up disagreeing with its own ledger.

    Raises BackwardMove when `to` is not ahead, and ValueError when `to` is None, since a pointer that
    names nothing is indistinguishable from no pointer at all.
    """
    if to is None:
        raise ValueError("a pointer must name a version; None is not a version")
    if pointer is not None and not _ahead(to, pointer.version):
        raise BackwardMove(
            f"refusing to move the published pointer from {pointer.version!r} to {to!r}: "
            "a published version is never withdrawn by moving the pointer back"
        )
    return Pointer(version=to, updated_at=now)


def visible(pointer: Optional[Pointer], version: Any) -> bool:
    """Say whether a reader may read `version`: it is at or before what the pointer names.

    False when `pointer` is None -- nothing has been published, so nothing is readable. That is the
    conservative answer and the correct one: before the first successful run, the versioned keys that
    exist are precisely the ones that failed.
    """
    if pointer is None:
        return False
    return not _ahead(version, pointer.version)


def newest_visible(pointer: Optional[Pointer], available: Iterable[Any]) -> Optional[Any]:
    """The newest of `available` that a reader may read, or None if none of them may be.

    `available` is typically a listing. Passing a listing here rather than trusting `pointer.version`
    directly matters when versions can be removed by retention: the pointer may name something that
    is no longer there, and a reader needs the newest version that is both published and present.
    """
    readable = [version for version in available if visible(pointer, version)]
    if not readable:
        return None
    return max(readable)


def _ahead(candidate: Any, current: Any) -> bool:
    """Whether `candidate` sorts strictly after `current`, with a clear error on mixed types."""
    try:
        return candidate > current
    except TypeError as error:
        raise ValueError(
            f"versions {candidate!r} and {current!r} cannot be ordered against each other; "
            "compare dates as dates and run numbers as integers, not as mixed types"
        ) from error
