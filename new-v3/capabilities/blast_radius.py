"""Bound how much one run may touch, by fraction and floor and absolute cap.

Capability
    Decide how many items a run may act on, given a population, a proportional
    limit, a small-population floor, an absolute cap and the work a previous
    attempt already did -- refusing a configuration whose rails contradict each
    other.

Design problem
    A guard on "how much can one run change" needs three different limits,
    because each fails where the others work:

      * a fraction alone is useless on a small population.  Ten percent of six
        items is zero, so the run does nothing and reports success.
      * a floor alone is useless on a large one.  A floor of fifty on a
        population of sixty is not a bound.
      * neither bounds the absolute worst case.  Ten percent of four million is
        four hundred thousand, which is not a blast radius anybody agreed to.

    Combining them introduces a configuration failure that is worse than having
    no guard, because it looks like a strict one: a cap above the fraction's
    result never binds, so the operator who raised the cap believes they
    tightened something.  That combination has to be refused at configuration
    time, not discovered at run time.

    And the prior work has to be subtracted by run, not by attempt.  A retry that
    re-mints its own budget turns a bounded operation into an unbounded one, one
    attempt at a time.

Shape
    Rails(fraction, floor, cap)
    allowance(population, rails, *, already_done=0) -> Allowance
    validate(rails, *, expected_population) -> None

Deliberately not
    Does not act, select, or order items.  Does not resolve a sentinel ("all",
    "none") itself -- those are resolved by the caller *before* the numeric rails,
    so a sentinel cannot be compared against a fraction.  Does not treat an empty
    population as satisfied.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where a proportional
    guard and an absolute cap were both configured and the cap was above every
    value the fraction could produce.
"""

from __future__ import annotations

from typing import NamedTuple

BLOCKED_EMPTY = "blocked-empty-population"
BLOCKED_EXHAUSTED = "blocked-budget-exhausted"
ALLOWED = "allowed"


class Rails(NamedTuple):
    fraction: float  # proportion of the population, 0 < fraction <= 1
    floor: int  # smallest allowance on a small population
    cap: int  # absolute ceiling, whatever the fraction says


class Allowance(NamedTuple):
    status: str
    permitted: int
    binding_rail: str
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == ALLOWED and self.permitted > 0


def validate(rails: Rails, *, expected_population: int) -> None:
    """Raise on rails that cannot all bind at the expected size.

    The cap must be reachable by the fraction at the expected population,
    otherwise it never binds and raising it only appears to tighten the guard.
    """
    if not 0 < rails.fraction <= 1:
        raise ValueError("the fraction must satisfy 0 < fraction <= 1, got %r" % (rails.fraction,))
    if rails.floor < 1:
        raise ValueError(
            "the floor must be at least 1; a floor of zero makes the guard do nothing "
            "on a small population and report success"
        )
    if rails.cap < 1:
        raise ValueError("the cap must be at least 1")
    if rails.cap < rails.floor:
        raise ValueError(
            "the cap (%d) is below the floor (%d), so the floor can never apply"
            % (rails.cap, rails.floor)
        )
    if expected_population > 0:
        reachable = rails.fraction * expected_population
        if rails.cap > reachable:
            raise ValueError(
                "the cap (%d) exceeds what the fraction can produce at the expected "
                "population (%.1f); it never binds, and raising it only appears to "
                "tighten the guard" % (rails.cap, reachable)
            )


def allowance(
    population: int, rails: Rails, *, already_done: int = 0
) -> Allowance:
    """How many items this run may act on.

    ``already_done`` is the work a previous attempt of the *same logical run*
    performed, identified from a ledger.  Subtracting it is what stops a retry
    re-minting the budget.
    """
    if population < 0:
        raise ValueError("the population must not be negative")
    if already_done < 0:
        raise ValueError("prior work must not be negative")

    if population == 0:
        return Allowance(
            BLOCKED_EMPTY,
            0,
            "population",
            "the population is empty; that is a blind read, not a clean one, and no "
            "allowance is derived from it",
        )

    proportional = int(rails.fraction * population)
    candidates = (
        ("fraction", proportional),
        ("floor", rails.floor),
        ("cap", rails.cap),
    )

    # The floor raises a small proportional result; the cap lowers everything.
    base = max(proportional, rails.floor)
    permitted = min(base, rails.cap)

    if permitted == rails.cap and rails.cap <= base:
        binding = "cap"
    elif base == rails.floor and rails.floor > proportional:
        binding = "floor"
    else:
        binding = "fraction"

    remaining = permitted - already_done
    if remaining <= 0:
        return Allowance(
            BLOCKED_EXHAUSTED,
            0,
            binding,
            "the run's allowance of %d (bound by the %s) was already spent by a "
            "previous attempt, which did %d" % (permitted, binding, already_done),
        )

    detail = ", ".join("%s=%d" % pair for pair in candidates)
    return Allowance(
        ALLOWED,
        remaining,
        binding,
        "%d of %d item(s) permitted, bound by the %s (%s), less %d already done"
        % (remaining, population, binding, detail, already_done),
    )
