"""Capability: give every sub-step a strictly smaller budget than its parent, and refuse a sub-step
that cannot finish BEFORE starting it rather than timing out after.

Design problem:
    An operation has a budget -- a request timeout, a function's remaining runtime, a queue's
    visibility window -- and does several things inside it. Each of those things is given its own
    timeout, chosen independently, and the arithmetic is never checked. Three consequences, all of
    which present as "it timed out" with no clue which bound was wrong.

    - **A sub-step's timeout exceeds the parent's remaining time.** The parent dies mid-call, so the
      sub-step's own timeout never fires and its error never happens; the caller sees the parent's
      timeout and learns nothing about which dependency was slow. Worse, work that had already
      succeeded is abandoned because the parent had no time left to record it.
    - **A sub-step starts with no hope of finishing.** Four seconds left, a call that takes thirty.
      It is started anyway, times out, and the four seconds are spent twice -- once waiting and once
      not having the result. A positive floor -- the least amount of time worth starting with --
      turns that into an immediate, recorded skip. The skip is cheaper *and* more informative than
      the timeout, because it says the budget ran out rather than that the dependency is broken.
    - **No reserve for the caller's own closing work.** The budget is spent entirely on the calls, so
      there is nothing left to write the result, release the claim, or emit the metric. The operation
      succeeds and loses its own output. A margin reserved up front is the only fix; subtracting it
      at the end is too late.

    One more that is specific and worth naming: a client deadline longer than the server's own cap
    guarantees the client waits for a response the server will never send. The client's budget has to
    be the shorter of the two, which means the server's cap is a declared input, not an assumption.

Shape:
    Deadline(seconds, *, clock=time.monotonic)
      .left()                                    -> seconds remaining, never negative
      .expired()                                 -> bool
      .budget(want, *, margin, floor) -> float | None    (None means: skip and record it)
      .child(want, *, margin, floor) -> Deadline | None
    capped(want, *, server_cap) -> float

Deliberately not:
    - It does not sleep, retry, cancel or decide what to do when it returns None. Returning None
      rather than raising is deliberate: a skipped sub-step is usually a degraded success the caller
      records, not an error, and that judgement is the caller's.
    - It does not read a clock of its own. `clock` is injected so the behaviour is testable without
      sleeping, and so one operation shares one clock across every sub-step.
    - It does not know what a sub-step costs. `want` is the caller's estimate; this only ensures the
      estimate is clamped to what is actually available.
    - It does not propagate across process boundaries. Passing a deadline to a remote callee is a
      protocol question -- a header, a field -- and belongs with whatever speaks that protocol.

Evidence:
    Failure class 2 (a bound that does not bind). Drawn from a survey that found a parent-deadline
    clamp already present in one client -- refusing a retry sleep that would overrun it -- with two
    edges missing everywhere: no positive floor, so a sub-step with seconds left is started rather
    than skipped, and no reserve for the parent's own closing work. The client-deadline-above-
    server-cap inversion appeared nowhere.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from ground_rules.errors import InputError
from ground_rules.require import require_finite

__all__ = ["Deadline", "capped"]


class Deadline:
    """One budget per operation. Every sub-step gets a strictly smaller one.

    Constructed with the seconds available now; `clock` must be monotonic, because a wall clock can
    step backwards and turn a deadline into an unbounded wait.
    """

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        seconds = require_finite(seconds, what="seconds")
        if seconds < 0:
            raise InputError(f"seconds must not be negative, got {seconds}")
        self._clock = clock
        self._ends_at = clock() + seconds

    def left(self) -> float:
        """Seconds remaining, floored at zero so arithmetic downstream cannot go negative."""
        return max(0.0, self._ends_at - self._clock())

    def expired(self) -> bool:
        return self.left() <= 0.0

    def budget(self, want: float, *, margin: float, floor: float) -> Optional[float]:
        """Seconds this sub-step may take, or None meaning do not start it and record that you did not.

        `want` is what the sub-step would like. `margin` is time reserved for the caller's own closing
        work -- writing the result, releasing a claim, emitting a metric -- and is subtracted before
        anything is offered, because an operation that succeeds and cannot record its own output has
        failed. `floor` is the least amount of time worth starting with.

        None is the useful return. It is the difference between "we ran out of budget and skipped the
        enrichment" and "the enrichment timed out", which look identical in a log and have completely
        different causes.

        Raises InputError for a floor of zero or less: without a positive floor this degrades to
        refusing only at exactly zero remaining, which is the behaviour it exists to improve on.
        """
        want = require_finite(want, what="want")
        margin = require_finite(margin, what="margin")
        floor = require_finite(floor, what="floor")
        if want <= 0:
            raise InputError(f"want must be positive, got {want}")
        if margin < 0:
            raise InputError(f"margin must not be negative, got {margin}")
        if floor <= 0:
            raise InputError(
                f"floor must be positive, got {floor}; without one this only refuses at zero "
                "remaining, so a sub-step with no hope of finishing is still started"
            )
        allowed = min(want, self.left() - margin)
        return allowed if allowed >= floor else None

    def child(self, want: float, *, margin: float, floor: float) -> Optional["Deadline"]:
        """A nested Deadline for a sub-step, or None on the same terms as `budget`.

        For a sub-step that itself subdivides. The child shares this deadline's clock, so the whole
        tree agrees about what time it is -- two clocks in one operation is how a budget appears to
        grow partway down.
        """
        allowed = self.budget(want, margin=margin, floor=floor)
        if allowed is None:
            return None
        return Deadline(allowed, clock=self._clock)


def capped(want: float, *, server_cap: float) -> float:
    """The shorter of what the caller wants and what the server will ever give.

    A client deadline longer than the server's own cap guarantees the client waits for a response
    that is never coming: the server abandons the work at its cap and the client sits until its own,
    attributing the delay to the network. The cap is a declared input because it cannot be
    discovered -- it is in the dependency's documentation, and writing it at the call site is what
    makes the inversion visible in review.
    """
    want = require_finite(want, what="want")
    server_cap = require_finite(server_cap, what="server_cap")
    if want <= 0:
        raise InputError(f"want must be positive, got {want}")
    if server_cap <= 0:
        raise InputError(f"server_cap must be positive, got {server_cap}")
    return min(want, server_cap)
