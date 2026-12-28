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

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_finite, require_sequence_not_str, require_unique_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = ["LIVE_OWNER", "TOO_YOUNG", "NO_MARKER", "VERDICT_OF", "Candidate", "Retention", "Plan", "Leak",
           "Outcome", "plan", "apply", "require_clean"]

LIVE_OWNER = "live-owner"
TOO_YOUNG = "too-young"
NO_MARKER = "no-owner-marker"

# A retained directory is not a failure: the sweep is declining to destroy what it cannot show is
# abandoned. Only a leak fails, and that is `Outcome.verdict`.
VERDICT_OF = {LIVE_OWNER: PASS, TOO_YOUNG: PASS, NO_MARKER: PASS}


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
    examined: int = 0  # directories the plan decided on: removed, leaked or retained

    @property
    def verdict(self) -> str:
        """FAIL on any leak; INCONCLUSIVE when the plan covered no directory; else PASS."""
        if self.leaked:
            return FAIL
        return PASS if self.examined else INCONCLUSIVE

    @property
    def ok(self) -> bool:
        """A leak is a failure, not a warning, and a sweep that looked at nothing is not a clean one."""
        return self.verdict == PASS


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
    window = require_finite(max_age_seconds, what="max_age_seconds")
    if window < 0:
        raise InputError("max_age_seconds must not be negative")
    if not callable(is_alive):
        raise InputError("is_alive must be callable")
    candidates = require_sequence_not_str(candidates, what="candidates")
    for candidate in candidates:
        if not isinstance(candidate, Candidate):
            raise InputError("candidates must hold Candidate rows, not %s" % type(candidate).__name__)
        # A NaN age would compare as not-too-young and so become removable: refuse it.
        require_finite(candidate.age_seconds, what="age_seconds of %s" % candidate.name)
        if isinstance(candidate.owner_pid, bool) or not (
            candidate.owner_pid is None or isinstance(candidate.owner_pid, int)
        ):
            raise InputError("owner_pid of %s must be an int or None" % candidate.name)
    require_unique_names(candidates, what="candidate names", name_of=lambda candidate: candidate.name)
    max_age_seconds = window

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
    if not isinstance(plan_, Plan):
        raise InputError("apply takes a Plan, not %s" % type(plan_).__name__)
    if not callable(remove):
        raise InputError("remove must be callable")
    removed = []
    leaked = []

    for name in plan_.removable:
        try:
            remove(name)
        except Exception as exc:  # noqa: BLE001 -- the failure is the product here
            leaked.append(Leak(name, "%s: %s" % (type(exc).__name__, exc)))
        else:
            removed.append(name)

    return Outcome(tuple(removed), tuple(leaked), len(plan_.removable) + len(plan_.retained))


def require_clean(outcome: Outcome) -> Outcome:
    """Raise Unsatisfied when anything leaked. A sweep that looked at nothing returns, with its
    INCONCLUSIVE verdict for the caller to read."""
    if outcome.leaked:
        lines = "\n".join("  %s: %s" % (leak.name, leak.error) for leak in outcome.leaked)
        raise Unsatisfied(
            "%d directory(ies) leaked after removing %d:\n%s"
            % (len(outcome.leaked), len(outcome.removed), lines),
            result=outcome,
        )
    return outcome
