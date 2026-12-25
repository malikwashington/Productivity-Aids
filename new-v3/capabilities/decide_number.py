"""Allocate decision numbers at land time, with branch reservations and collision detection.

Capability
    Reserve a decision number on a branch, detect two branches holding the same
    number, allocate the final number when the record lands, and report churn --
    decisions superseded within a short window of being made.

Design problem
    Decision records are numbered, and the number is chosen when the record is
    *written* -- on a branch, before anybody else's branch is visible.  Two people
    writing a decision the same week both pick the next number, both are correct
    at the time, and the collision surfaces at merge, when the easy fix is to
    renumber one of them.  Renumbering breaks every reference anybody has already
    written to it.

    Allocating at land time fixes the collision and loses something: a branch has
    nothing to refer to while it is in progress, so cross-references cannot be
    written until the number exists.  A reservation closes that -- a provisional
    number tied to a branch, which collides visibly rather than silently, and
    becomes the final number if it is still free.

    Churn is the companion signal.  A decision superseded within days of being
    made is not a healthy record of a changed mind; it is a decision taken without
    the information it needed, and the pattern is only visible by looking at the
    interval.

Shape
    reserve(state, branch, *, now) -> (state, number)
    collisions(state) -> [Collision]
    land(state, branch, *, now) -> (state, number)
    churn(state, *, days, now) -> [Churned]

Deliberately not
    Does not renumber -- that breaks every reference already written.  Does not
    parse a document.  Does not sample a clock.  Does not resolve a collision
    automatically: both sides are reported and a person chooses, because the
    choice is about which decision is which.

Evidence
    Failure class 4 (destroying a record that outlives its context).  Observed
    where two branches reserved the same number and the merge renumbered one,
    breaking references already written to it.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Sequence, Tuple


class Reservation(NamedTuple):
    branch: str
    number: int
    reserved_at: float


class Landed(NamedTuple):
    number: int
    branch: str
    landed_at: float
    superseded_by: Optional[int] = None
    superseded_at: Optional[float] = None


class State(NamedTuple):
    reservations: Tuple[Reservation, ...] = ()
    landed: Tuple[Landed, ...] = ()

    @property
    def highest(self) -> int:
        numbers = [record.number for record in self.landed]
        numbers.extend(reservation.number for reservation in self.reservations)
        return max(numbers) if numbers else 0


class Collision(NamedTuple):
    number: int
    branches: Tuple[str, ...]
    detail: str


class Churned(NamedTuple):
    number: int
    days: float
    detail: str


def reserve(state: State, branch: str, *, now: float) -> Tuple[State, int]:
    """Reserve a provisional number for a branch.

    A reservation exists so a branch in progress has something to cite.  It
    collides *visibly* rather than silently, which is the whole point.
    """
    if not branch:
        raise ValueError("a reservation must name its branch")
    existing = next((r for r in state.reservations if r.branch == branch), None)
    if existing is not None:
        return state, existing.number

    number = state.highest + 1
    return (
        state._replace(reservations=state.reservations + (Reservation(branch, number, now),)),
        number,
    )


def collisions(state: State) -> Sequence[Collision]:
    """Report numbers held by more than one branch, or by a branch and a landed record."""
    by_number: Mapping[int, list] = {}
    for reservation in state.reservations:
        by_number.setdefault(reservation.number, []).append(reservation.branch)
    for record in state.landed:
        by_number.setdefault(record.number, []).append("landed:%s" % record.branch)

    found = []
    for number in sorted(by_number):
        holders = sorted(by_number[number])
        if len(holders) > 1:
            found.append(
                Collision(
                    number,
                    tuple(holders),
                    "number %d is held by %s; renumbering either one breaks every "
                    "reference already written to it, so a person chooses which "
                    "decision is which" % (number, ", ".join(holders)),
                )
            )
    return tuple(found)


def land(state: State, branch: str, *, now: float) -> Tuple[State, int]:
    """Allocate the final number as the record lands.

    The reserved number is kept when it is still free; otherwise the next free
    number is allocated -- and the reservation's collision was already visible.
    """
    reservation = next((r for r in state.reservations if r.branch == branch), None)
    taken = {record.number for record in state.landed}

    if reservation is not None and reservation.number not in taken:
        number = reservation.number
    else:
        number = max(state.highest, max(taken) if taken else 0) + 1

    remaining = tuple(r for r in state.reservations if r.branch != branch)
    return (
        state._replace(
            reservations=remaining,
            landed=state.landed + (Landed(number, branch, now),),
        ),
        number,
    )


def supersede(
    state: State, number: int, *, by: int, now: float
) -> State:
    """Record that one decision supersedes another, in both directions."""
    if number == by:
        raise ValueError("a decision cannot supersede itself")
    numbers = {record.number for record in state.landed}
    for candidate in (number, by):
        if candidate not in numbers:
            raise ValueError("decision %d has not landed" % candidate)

    updated = []
    for record in state.landed:
        if record.number == number:
            if record.superseded_by is not None:
                raise ValueError(
                    "decision %d is already superseded by %d" % (number, record.superseded_by)
                )
            updated.append(record._replace(superseded_by=by, superseded_at=now))
        else:
            updated.append(record)
    return state._replace(landed=tuple(updated))


def churn(state: State, *, days: float = 14.0, now: Optional[float] = None) -> Sequence[Churned]:
    """Decisions superseded within ``days`` of landing.

    Not a healthy record of a changed mind: a decision taken without the
    information it needed, and the pattern is only visible in the interval.
    """
    if days <= 0:
        raise ValueError("the churn window must be positive")
    window = days * 86_400

    found = []
    for record in state.landed:
        if record.superseded_at is None:
            continue
        interval = record.superseded_at - record.landed_at
        if interval <= window:
            found.append(
                Churned(
                    record.number,
                    interval / 86_400,
                    "superseded by %d after %.1f day(s); a decision reversed this fast "
                    "was taken without the information it needed"
                    % (record.superseded_by, interval / 86_400),
                )
            )
    return tuple(found)
