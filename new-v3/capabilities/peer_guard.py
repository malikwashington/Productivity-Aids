"""Skip, proceed, or refuse based on a named peer's active runs -- failing closed.

Capability
    Decide whether to start work given what a named peer process is doing: skip
    when the peer holds the ground, proceed when it demonstrably does not, and
    refuse when the answer is unreadable or ambiguous.

Design problem
    Two processes must not act on the same ground at once, and the usual guard
    asks "is the other one running".  Three answers come back and only two are
    handled:

      * it is running -- skip or wait.
      * it is not running -- proceed.
      * the query failed, timed out, returned a malformed answer, or returned
        several answers that disagree.

    The third is routinely folded into the second, because "no active runs found"
    and "could not find out" produce the same empty result.  Folding it that way
    is the worst available choice: the guard is most likely to fail exactly when
    the system is unhealthy, which is when the collision matters most.

    The wait is also asymmetric on purpose.  Both sides waiting for each other
    deadlocks; both sides proceeding collides.  One side polls for a bounded
    period and the other does not wait at all, which resolves it without
    coordination -- and the asymmetry has to be configured rather than emergent,
    or both sides end up with the same setting.

Shape
    assess(peer_runs, *, peer, readable, wait_seconds, waited_seconds) -> Decision

    ``peer_runs=None`` means the answer could not be read, which refuses.
    Decisions: PROCEED, SKIP, REFUSE.

Deliberately not
    Does not sleep, poll, or query -- it folds an observation.  Does not treat an
    unreadable answer as an empty one.  Does not make both sides wait.  Does not
    acquire a lock: this is a courtesy check in front of one, not a replacement
    for it.

Evidence
    Failure class 6 (trusting a channel that does not carry the guarantee).
    Observed where a peer-activity query failed during an incident and the guard
    read the failure as "nothing running".
"""

from __future__ import annotations

from typing import NamedTuple, Optional, Sequence

PROCEED = "proceed"
SKIP = "skip"
REFUSE = "refuse"


class Decision(NamedTuple):
    action: str
    peer: str
    active: int
    reason: str

    @property
    def may_start(self) -> bool:
        return self.action == PROCEED


def assess(
    peer_runs: Optional[Sequence[str]],
    *,
    peer: str,
    readable: bool = True,
    wait_seconds: float = 0.0,
    waited_seconds: float = 0.0,
    ambiguous: bool = False,
) -> Decision:
    """Decide whether to start, given what the peer appears to be doing.

    ``peer_runs=None`` or ``readable=False`` refuses.  The guard is most likely
    to fail when the system is unhealthy, which is when a collision matters most.
    """
    if not peer:
        raise ValueError("the peer must be named; a guard against nothing guards nothing")
    if wait_seconds < 0 or waited_seconds < 0:
        raise ValueError("wait durations must not be negative")

    if peer_runs is None or not readable:
        return Decision(
            REFUSE,
            peer,
            0,
            "the activity of %r could not be read; 'no active runs found' and 'could "
            "not find out' are the same empty result and opposite conclusions" % peer,
        )

    if ambiguous:
        return Decision(
            REFUSE,
            peer,
            len(peer_runs),
            "the answer about %r was ambiguous; an answer that disagrees with itself "
            "is not an answer" % peer,
        )

    active = list(peer_runs)
    if not active:
        return Decision(
            PROCEED,
            peer,
            0,
            "%r has no active runs, read successfully" % peer,
        )

    if waited_seconds >= wait_seconds:
        return Decision(
            SKIP,
            peer,
            len(active),
            "%r has %d active run(s) (%s) after waiting %.0fs of a %.0fs allowance; "
            "skipping rather than waiting further, because both sides waiting for "
            "each other deadlocks"
            % (peer, len(active), ", ".join(active[:3]), waited_seconds, wait_seconds),
        )

    return Decision(
        SKIP,
        peer,
        len(active),
        "%r has %d active run(s); %.0fs of the %.0fs wait allowance remains"
        % (peer, len(active), wait_seconds - waited_seconds, wait_seconds),
    )


def asymmetric_waits(*, waiting_side: str, eager_side: str, seconds: float = 900.0):
    """Return the wait allowance for each side, enforcing the asymmetry.

    The asymmetry must be configured rather than emergent: if both sides derive
    their own setting they end up with the same one, and the deadlock or the
    collision comes back.
    """
    if waiting_side == eager_side:
        raise ValueError("the two sides must be different")
    if seconds <= 0:
        raise ValueError("the waiting side's allowance must be positive")
    return {waiting_side: seconds, eager_side: 0.0}
