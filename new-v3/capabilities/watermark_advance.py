"""Advance a watermark by maximum, never by assignment, and say why when it holds.

Capability
    Move a progress cursor forward using a maximum rather than an assertion,
    reporting which of the four outcomes occurred -- advanced, kept-newer, set,
    replaced -- and encoding the reasons a cursor must not advance.

Design problem
    A watermark records how far a process got, and the natural implementation
    assigns the newest value seen.  Assignment moves it *backwards* whenever a
    slower run finishes after a faster one, or a retry reprocesses an earlier
    range, or a page arrives out of order.  Going backwards reprocesses data,
    which is usually harmless, and going backwards *and then forwards* skips the
    window in between, which is not.

    Asserting monotonicity instead -- raising when the candidate is older -- is
    worse in a different way: out-of-order completion is normal, so the assertion
    fires constantly and gets removed. A maximum is correct and silent, provided
    the outcome is reported, because "kept the newer value" and "advanced" are
    operationally different and both look like success.

    Two further rules:

      * an opaque cursor cannot be compared.  A continuation token has no
        ordering, so maximum is meaningless; it may only be replaced, and that
        has to be a distinct outcome rather than an ordering it fails.
      * the reasons *not* to advance belong in the payload, not in a log.  A
        process that did not advance because its read was incomplete, its budget
        was spent, its source was unreadable, or it found nothing, needs the
        reason carried forward -- those four produce the same unchanged cursor
        and need different responses.

Shape
    advance(current, candidate, *, comparable=True) -> Outcome
    hold(reason) -> Hold

    Outcomes: ADVANCED, KEPT_NEWER, SET, REPLACED.
    Hold reasons: INCOMPLETE_READ, BUDGET_SPENT, UNREADABLE_SOURCE, NOTHING_NEW.

Deliberately not
    Does not persist.  Does not raise on an older candidate -- out-of-order
    completion is normal, and an assertion that fires constantly is removed.
    Does not compare an opaque cursor.  Does not invent a reason for holding.

Evidence
    Failure class 1 (silent wrong result).  Observed where assignment moved a
    cursor backwards on a retry and the window between the two positions was
    never reprocessed.
"""

from __future__ import annotations

from typing import Any, NamedTuple, Optional

ADVANCED = "advanced"
KEPT_NEWER = "kept-newer"
SET = "set"
REPLACED = "replaced"

INCOMPLETE_READ = "incomplete-read"
BUDGET_SPENT = "budget-spent"
UNREADABLE_SOURCE = "unreadable-source"
NOTHING_NEW = "nothing-new"

HOLD_REASONS = (INCOMPLETE_READ, BUDGET_SPENT, UNREADABLE_SOURCE, NOTHING_NEW)


class Outcome(NamedTuple):
    action: str
    value: Any
    previous: Any
    reason: str

    @property
    def moved(self) -> bool:
        return self.action in (ADVANCED, SET, REPLACED)


class Hold(NamedTuple):
    reason: str
    detail: str

    @property
    def retriable(self) -> bool:
        """Whether the hold is expected to clear on a later pass without a fix."""
        return self.reason in (BUDGET_SPENT, NOTHING_NEW)


def advance(current: Optional[Any], candidate: Any, *, comparable: bool = True) -> Outcome:
    """Move the watermark, by maximum when the cursor is orderable.

    ``comparable=False`` marks an opaque cursor -- a continuation token with no
    ordering -- which may only be replaced.  Replacement is its own outcome
    rather than an ordering it silently fails.
    """
    if candidate is None:
        raise ValueError(
            "a candidate of None is not a position; use hold() to record why the "
            "cursor did not move"
        )

    if current is None:
        return Outcome(SET, candidate, None, "no previous position; set to %r" % (candidate,))

    if not comparable:
        return Outcome(
            REPLACED,
            candidate,
            current,
            "the cursor is opaque and carries no ordering, so it is replaced rather "
            "than compared",
        )

    if candidate > current:
        return Outcome(
            ADVANCED,
            candidate,
            current,
            "advanced from %r to %r" % (current, candidate),
        )

    if candidate == current:
        return Outcome(
            KEPT_NEWER,
            current,
            current,
            "the candidate equals the current position; nothing moved",
        )

    return Outcome(
        KEPT_NEWER,
        current,
        current,
        "the candidate %r is older than the current position %r, which happens "
        "whenever a slower run finishes after a faster one; the newer value is kept "
        "rather than asserted over, because an assertion here fires constantly and "
        "gets removed" % (candidate, current),
    )


def hold(reason: str, detail: str = "") -> Hold:
    """Record why the cursor did not move, from the closed reason set.

    All four reasons produce the same unchanged cursor and need different
    responses, so the reason travels in the payload rather than in a log.
    """
    if reason not in HOLD_REASONS:
        raise ValueError(
            "%r is not a hold reason; expected one of %s"
            % (reason, ", ".join(HOLD_REASONS))
        )
    return Hold(reason, detail)
