"""Require an outer budget to exceed the worst case its inner budgets allow.

Capability
    Check a nest of time budgets -- job over stage over step over attempt -- so
    that each outer bound exceeds the worst case its children can actually
    produce, counting repetition and fan-out.

Design problem
    Every level has a timeout, so every level looks bounded.  The arithmetic
    between levels is what nobody does, and two mistakes recur:

      * a timeout applied *per child* rather than to the group.  A stage budget of
        ten minutes applied to each of ten steps is a stage that can run a hundred
        minutes, and the configuration says ten.  Nothing is misconfigured at any
        single level.
      * retries left out of the worst case.  A step with a five-minute budget and
        three attempts is a fifteen-minute step, and the enclosing budget was set
        against the five.

    The consequence is not just a long run: the outer timeout fires somewhere
    unpredictable, so the failure is attributed to whichever child was unlucky
    enough to be running, and the real cause -- the arithmetic -- is never
    examined because each level's number looks deliberate.

    A lint that checks "is a timeout present" certifies all of this as correct,
    which is worse than not checking, because the presence of the lint is taken
    as the arithmetic having been done.

Shape
    Budget(name, seconds, repeats, children, applies_per_child)
    worst_case(budget) -> float
    audit(budget) -> Report

    ``applies_per_child=True`` records the per-child misreading explicitly, so the
    report can name it rather than only reporting the resulting overrun.

Deliberately not
    Does not sleep, time, or enforce anything at runtime -- this is the check that
    runs before.  Does not invent a budget for a level that declares none: an
    unbounded level is reported, never assumed.  Does not add slack; the caller
    declares the margin it wants, because a default margin hides the case where
    the numbers are equal.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where a stage timeout
    was applied to each step, so a ten-step stage could run ten times its nominal
    budget with no outer bound.
"""

from __future__ import annotations

from typing import NamedTuple, Optional, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_count, require_finite, require_finite_or_none
from ground_rules.verdict import FAIL, from_counts

__all__ = ["UNBOUNDED", "OVERRUN", "PER_CHILD_BUDGET", "NO_MARGIN", "VERDICT_OF", "Budget", "Finding",
           "Report", "NotNested", "worst_case", "audit", "assert_nested"]

UNBOUNDED = "unbounded"
OVERRUN = "overrun"
PER_CHILD_BUDGET = "per-child-budget"
NO_MARGIN = "no-margin"

# Every finding kind is a bound that does not bind.
VERDICT_OF = {UNBOUNDED: FAIL, OVERRUN: FAIL, PER_CHILD_BUDGET: FAIL, NO_MARGIN: FAIL}


class Budget(NamedTuple):
    name: str
    seconds: Optional[float]  # None means this level declares no bound
    repeats: int = 1  # attempts, including the first
    children: Tuple["Budget", ...] = ()
    applies_per_child: bool = False
    parallel_children: bool = False


class Finding(NamedTuple):
    kind: str
    level: str
    declared: Optional[float]
    required: float
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    checked: int = 0  # levels walked; a report that walked none judges nothing

    @property
    def verdict(self) -> str:
        return from_counts(checked=self.checked, failed=len(self.findings))

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


class NotNested(Unsatisfied):
    """An outer budget does not bound its children. `.result` is the Report."""


def worst_case(budget: Budget) -> float:
    """The longest this level can actually run, counting repeats and children.

    Sequential children sum; parallel children take the maximum.  A level with no
    children is its own declared budget times its repeats; a level with no
    declared budget contributes what its children demand.
    """
    repeats = require_count(budget.repeats, what="%s repeats" % budget.name)
    if repeats < 1:
        raise InputError("%s declares %d repeats; at least one attempt must run" % (budget.name, repeats))
    seconds = require_finite_or_none(budget.seconds, what="%s seconds" % budget.name)
    if seconds is not None and seconds < 0:
        raise InputError("%s declares %g seconds; a budget must not be negative" % (budget.name, seconds))

    if budget.children:
        each = [worst_case(child) for child in budget.children]
        inner = max(each) if budget.parallel_children else sum(each)
    else:
        inner = 0.0

    own = seconds if seconds is not None else inner
    if budget.children:
        own = max(own, inner) if seconds is not None else inner

    return own * repeats


def _children_demand(budget: Budget) -> float:
    if not budget.children:
        return 0.0
    each = [worst_case(child) for child in budget.children]
    return max(each) if budget.parallel_children else sum(each)


def audit(budget: Budget, *, margin_seconds: float = 0.0) -> Report:
    """Walk the nest and report every level whose bound does not bind.

    ``margin_seconds`` is the slack the caller requires between an outer budget
    and its worst inner case.  It defaults to zero so an exactly-equal pair is
    visible as its own finding rather than being quietly accepted.
    """
    margin_seconds = require_finite(margin_seconds, what="margin_seconds")
    if margin_seconds < 0:
        raise InputError("the margin must not be negative")
    worst_case(budget)  # refuses a NaN, infinite or negative bound anywhere in the nest

    findings = []
    walked = [0]

    def walk(level: Budget) -> None:
        walked[0] += 1
        demand = _children_demand(level)

        if level.seconds is None:
            findings.append(
                Finding(
                    UNBOUNDED,
                    level.name,
                    None,
                    demand,
                    "this level declares no budget; an unbounded level is reported, "
                    "never assumed, and its children can run %.0fs" % demand,
                )
            )
        elif level.applies_per_child and level.children:
            effective = level.seconds * len(level.children)
            findings.append(
                Finding(
                    PER_CHILD_BUDGET,
                    level.name,
                    level.seconds,
                    effective,
                    "the budget is applied to each of %d children, so this level can "
                    "run %.0fs while the configuration says %.0fs"
                    % (len(level.children), effective, level.seconds),
                )
            )
        elif level.children:
            if level.seconds < demand:
                findings.append(
                    Finding(
                        OVERRUN,
                        level.name,
                        level.seconds,
                        demand,
                        "declares %.0fs and its children can take %.0fs; the outer "
                        "timeout fires somewhere unpredictable and the failure is "
                        "blamed on whichever child was running"
                        % (level.seconds, demand),
                    )
                )
            elif level.seconds <= demand or level.seconds < demand + margin_seconds:
                findings.append(
                    Finding(
                        NO_MARGIN,
                        level.name,
                        level.seconds,
                        demand + margin_seconds,
                        "declares %.0fs against a worst case of %.0fs, inside the "
                        "required margin of %.0fs" % (level.seconds, demand, margin_seconds),
                    )
                )

        for child in level.children:
            walk(child)

    walk(budget)
    return Report(tuple(findings), walked[0])


def assert_nested(budget: Budget, *, margin_seconds: float = 0.0) -> Report:
    """Raise when any outer budget fails to bound its children."""
    report = audit(budget, margin_seconds=margin_seconds)
    if report.findings:
        lines = "\n".join("  [%s] %s: %s" % (f.kind, f.level, f.detail) for f in report.findings)
        raise NotNested(
            "%d budget(s) do not bind (worst case %.0fs):\n%s"
            % (len(report.findings), worst_case(budget), lines),
            result=report,
        )
    return report
