"""One expiring lease per subject, released only by its holder, with monotonic stamps.

Capability
    Grant an expiring lease over a named subject, release it only on proof of
    holding, retry within a bounded reserve, and mint a stamp inside the claim
    that is forced strictly later than any already recorded.

Design problem
    A lock at store grain serialises everything, which turns independent work on
    different subjects into a queue.  A lock per subject is what is wanted, and
    three details decide whether it holds:

      * the lease must expire.  A holder that dies without releasing holds the
        subject forever, and the only recovery is a person.
      * release must be holder-conditional.  Without that, a holder whose lease
        expired -- and whose work a second holder has since taken over -- releases
        the *second* holder's lease when it finally finishes, and now two
        processes believe they hold it.
      * the retry must respect a reserve.  A caller that spends its whole budget
        waiting for a lease has none left to do the work, so it acquires the
        lease and immediately gives up holding it, having blocked everyone else
        for the duration.

    The stamp is the fourth.  A sequence number taken *outside* the claim can be
    taken by two processes at once; taken inside, and forced past the maximum
    already recorded, it is unique and ordered even when clocks disagree.

Shape
    acquire(leases, subject, holder, *, now, ttl) -> (leases, Claim)
    release(leases, subject, holder) -> leases       (raises if not the holder)
    next_stamp(recorded_max, *, now) -> int
    wait_plan(*, budget, reserve, poll) -> int

Deliberately not
    Does not sleep, poll, or persist -- the lease table is passed in and returned.
    Does not sample a clock.  Does not release a lease it does not hold, even an
    expired one.  Does not renew automatically: a renewal that happens without
    the holder asking hides a holder that has stopped working.

Evidence
    Failure class 6 (trusting a channel that does not carry the guarantee) and
    class 4.  Observed where a store-grain advisory lock serialised unrelated
    subjects, and where a stamp taken before the claim collided under contention.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Tuple

GRANTED = "granted"
HELD_BY_OTHER = "held-by-other"
RENEWED = "renewed"


class Lease(NamedTuple):
    holder: str
    expires_at: float


class Claim(NamedTuple):
    outcome: str
    subject: str
    holder: str
    expires_at: Optional[float]
    reason: str

    @property
    def granted(self) -> bool:
        return self.outcome in (GRANTED, RENEWED)


class NotTheHolder(ValueError):
    """A release was attempted by something that does not hold the lease."""


def acquire(
    leases: Mapping[str, Lease],
    subject: str,
    holder: str,
    *,
    now: float,
    ttl: float,
) -> Tuple[Mapping[str, Lease], Claim]:
    """Claim one subject.  Returns the new lease table and the outcome."""
    if not subject or not holder:
        raise ValueError("both the subject and the holder must be named")
    if ttl <= 0:
        raise ValueError(
            "a lease must expire; a holder that dies without releasing would otherwise "
            "hold the subject until a person intervenes"
        )

    existing = leases.get(subject)
    updated = dict(leases)

    if existing is not None and existing.expires_at > now and existing.holder != holder:
        return leases, Claim(
            HELD_BY_OTHER,
            subject,
            existing.holder,
            existing.expires_at,
            "%r holds %r for another %.0fs"
            % (existing.holder, subject, existing.expires_at - now),
        )

    expires_at = now + ttl
    updated[subject] = Lease(holder, expires_at)

    if existing is not None and existing.holder == holder and existing.expires_at > now:
        return updated, Claim(
            RENEWED, subject, holder, expires_at, "the existing holder extended its lease"
        )

    if existing is not None:
        return updated, Claim(
            GRANTED,
            subject,
            holder,
            expires_at,
            "the previous lease held by %r expired %.0fs ago"
            % (existing.holder, now - existing.expires_at),
        )

    return updated, Claim(GRANTED, subject, holder, expires_at, "no previous lease")


def release(
    leases: Mapping[str, Lease], subject: str, holder: str
) -> Mapping[str, Lease]:
    """Release a lease, only on proof of holding it.

    Raises when the caller is not the recorded holder.  Without this, a holder
    whose lease expired releases the lease of whoever took over, leaving two
    processes each believing they hold the subject.
    """
    existing = leases.get(subject)
    if existing is None:
        raise NotTheHolder("%r holds no lease on %r" % (holder, subject))
    if existing.holder != holder:
        raise NotTheHolder(
            "%r is not the holder of %r (%r is); releasing another holder's lease "
            "leaves two processes believing they hold it"
            % (holder, subject, existing.holder)
        )
    updated = dict(leases)
    del updated[subject]
    return updated


def next_stamp(recorded_max: Optional[int], *, now: float) -> int:
    """A monotonic stamp, taken inside the claim and forced past what is recorded.

    A stamp taken outside the claim can be taken by two processes at once.  Taken
    inside and forced past the recorded maximum, it is unique and ordered even
    when clocks disagree.
    """
    candidate = int(now)
    if recorded_max is None:
        return candidate
    return max(candidate, recorded_max + 1)


def wait_plan(*, budget: float, reserve: float, poll: float) -> int:
    """How many polls a caller may spend waiting, keeping a reserve for the work.

    Spending the whole budget waiting means acquiring the lease with nothing left
    to do with it, having blocked everyone else for the duration.
    """
    if poll <= 0:
        raise ValueError("the poll interval must be positive")
    if reserve <= 0:
        raise ValueError(
            "a reserve is required; a caller with none acquires the lease and "
            "immediately gives up holding it"
        )
    if budget <= reserve:
        return 0
    return int((budget - reserve) // poll)
