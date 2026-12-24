"""Sweep by owner liveness rather than by age, and report leaks as failures.

Capability
    Decide which working directories a sweep may remove, using an owner marker
    naming the process that created each one, and return what leaked as a named
    failure rather than omitting it from a success list.

Design problem
    A sweep over scratch directories uses age, because age is available.  Age is
    the wrong proxy for in-use, in both directions:

      * a long-running job's directory ages past the threshold while the job is
        still writing to it, and the sweep deletes the working set out from under
        it.  The job then fails somewhere unrelated.
      * a crashed job's directory is young, so it survives every sweep until it
        ages -- which means the disk fills with the output of the failure, not of
        the work.

    The signal that answers the real question is whether the process that created
    the directory is still alive, which means the creator has to write that down.
    That is the caller's half of the contract and cannot be inferred: this reads
    the marker and does not create it.

    The second half is about reporting.  A sweep that returns the list of things
    it removed hides a removal that failed, because a failure is simply an
    omission from that list, and nobody counts a list they did not write.  So the
    failures come back as their own sequence, and a non-empty one is a named
    failure for the caller rather than a logged warning.

Shape
    Candidate(name, owner_pid, age_seconds)
    plan(candidates, *, max_age_seconds, is_alive) -> Plan
    apply(plan, *, remove) -> Outcome

    ``is_alive(pid)`` and ``remove(name)`` are injected.  A Plan separates
    removable from retained with a reason per retention; an Outcome separates
    removed from leaked.

Deliberately not
    Does not create the owner marker -- writing it at creation time is the
    caller's half.  Does not sample a clock or call the operating system; both
    liveness and removal are injected, so this is testable and the destructive
    call stays visible at the call site.  Does not remove anything owned by a
    live process, however old it looks.  Does not swallow a removal error.

Evidence
    Failure class 4 (destroying human work) and class 1 (a silent wrong result).
    Observed where a sweep keyed on age removed a running job's working set, and
    where a removal failure was invisible because success was reported as a list.
"""

from __future__ import annotations

from typing import Callable, NamedTuple, Optional, Sequence, Tuple

LIVE_OWNER = "live-owner"
TOO_YOUNG = "too-young"
NO_MARKER = "no-owner-marker"


class Candidate(NamedTuple):
    name: str
    owner_pid: Optional[int]  # None means the marker is missing or unreadable
    age_seconds: float


class Retention(NamedTuple):
    name: str
    reason: str
    detail: str


class Plan(NamedTuple):
    removable: Tuple[str, ...]
    retained: Tuple[Retention, ...]

    def reason_for(self, name: str) -> Optional[str]:
        for retention in self.retained:
            if retention.name == name:
                return retention.reason
        return None


class Leak(NamedTuple):
    name: str
    error: str


class Outcome(NamedTuple):
    removed: Tuple[str, ...]
    leaked: Tuple[Leak, ...]

    @property
    def ok(self) -> bool:
        """A leak is a failure, not a warning: the caller must see it as one."""
        return not self.leaked


def plan(
    candidates: Sequence[Candidate],
    *,
    max_age_seconds: float,
    is_alive: Callable[[int], bool],
    remove_unmarked: bool = False,
) -> Plan:
    """Decide what may be removed.

    A directory whose owner is alive is never removable, however old it looks.
    A directory with no readable owner marker is retained by default: the marker
    is the only evidence of ownership, and removing what cannot be shown to be
    abandoned is the destructive direction of this guess.
    """
    if max_age_seconds < 0:
        raise ValueError("max_age_seconds must not be negative")

    removable = []
    retained = []

    for candidate in candidates:
        if candidate.owner_pid is None:
            if remove_unmarked and candidate.age_seconds > max_age_seconds:
                removable.append(candidate.name)
            else:
                retained.append(
                    Retention(
                        candidate.name,
                        NO_MARKER,
                        "no readable owner marker; retained because the marker is the "
                        "only evidence of abandonment",
                    )
                )
            continue

        if is_alive(candidate.owner_pid):
            retained.append(
                Retention(
                    candidate.name,
                    LIVE_OWNER,
                    "owner process %d is alive; age is not evidence of being unused"
                    % candidate.owner_pid,
                )
            )
            continue

        if candidate.age_seconds <= max_age_seconds:
            retained.append(
                Retention(
                    candidate.name,
                    TOO_YOUNG,
                    "owner process %d is gone but the directory is %.0fs old, within "
                    "the %.0fs window" % (candidate.owner_pid, candidate.age_seconds, max_age_seconds),
                )
            )
            continue

        removable.append(candidate.name)

    return Plan(tuple(removable), tuple(retained))


def apply(plan_: Plan, *, remove: Callable[[str], None]) -> Outcome:
    """Carry out the plan, returning removals and leaks separately.

    A removal that raised comes back in ``leaked``.  It is never reported as an
    omission from the removed list, because nobody counts a list they did not
    write.
    """
    removed = []
    leaked = []

    for name in plan_.removable:
        try:
            remove(name)
        except Exception as exc:  # noqa: BLE001 -- the failure is the product here
            leaked.append(Leak(name, "%s: %s" % (type(exc).__name__, exc)))
        else:
            removed.append(name)

    return Outcome(tuple(removed), tuple(leaked))


def require_clean(outcome: Outcome) -> Outcome:
    """Raise when anything leaked."""
    if outcome.leaked:
        lines = "\n".join("  %s: %s" % (leak.name, leak.error) for leak in outcome.leaked)
        raise ValueError(
            "%d directory(ies) leaked after removing %d:\n%s"
            % (len(outcome.leaked), len(outcome.removed), lines)
        )
    return outcome
