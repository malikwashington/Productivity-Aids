"""Four barriers between an append-then-replace plan and the replace.

Capability
    A pure gate for the replace half of an append-then-replace operation: every
    planned unit must be reported, the reported work-weight must equal the plan's,
    the planned scope must *equal* the live scope, and what was written must equal
    what was reported.

Design problem
    Append-then-replace is the safe shape -- build the new thing beside the old
    one, then swap -- and the swap is the moment every earlier mistake becomes
    permanent.  Four independent things can be wrong at that moment, and each one
    passes the check for the other three:

      * a unit was planned and never reported on.  It neither succeeded nor
        failed; it is simply missing from the results, and a results-only check
        sees a clean set.
      * the units reported add up to less work than the plan.  Every unit
        reported success and together they cover less ground -- partial pages,
        truncated ranges, a filter that narrowed mid-run.
      * the planned scope is a *subset* of the live scope.  The replace then
        removes live data the plan never intended to touch.  Subset is not good
        enough here: equality is the requirement, in both directions.
      * the rows written do not match the rows reported.  The report is the
        thing that was checked and the write is the thing that happened.

    The gate must be pure.  A gate that reads the world to decide is a gate that
    can fail to read it, and the failure mode of this gate is a destructive
    operation.

Shape
    Plan(units, work_weight, scope)
    Reported(units, work_weight, written)
    gate(plan, reported, *, live_scope) -> Verdict

Deliberately not
    Performs no I/O and reads nothing -- every input is supplied, so the gate
    cannot fail for a reason unrelated to the decision.  Does not replace or
    delete.  Does not accept a subset in either direction.  Does not round or
    tolerate a weight difference.

Evidence
    Failure class 4 (destroying human work) and class 1.  Observed where a
    replace removed live partitions a narrowed plan had never covered.
"""

from __future__ import annotations

from typing import FrozenSet, Iterable, NamedTuple, Tuple

UNREPORTED_UNIT = "unreported-unit"
UNPLANNED_UNIT = "unplanned-unit"
WEIGHT_MISMATCH = "weight-mismatch"
SCOPE_NOT_EQUAL = "scope-not-equal"
WRITE_MISMATCH = "write-mismatch"


class Plan(NamedTuple):
    units: FrozenSet[str]
    work_weight: int
    scope: FrozenSet[str]


class Reported(NamedTuple):
    units: FrozenSet[str]
    work_weight: int
    written: int


class Barrier(NamedTuple):
    kind: str
    detail: str


class Verdict(NamedTuple):
    barriers: Tuple[Barrier, ...]

    @property
    def may_replace(self) -> bool:
        return not self.barriers

    def of_kind(self, kind: str) -> Tuple[Barrier, ...]:
        return tuple(b for b in self.barriers if b.kind == kind)

    def describe(self) -> str:
        if self.may_replace:
            return "all four barriers cleared"
        return "%d barrier(s) not cleared:\n%s" % (
            len(self.barriers),
            "\n".join("  [%s] %s" % (b.kind, b.detail) for b in self.barriers),
        )


def plan_of(units: Iterable[str], work_weight: int, scope: Iterable[str]) -> Plan:
    return Plan(frozenset(units), work_weight, frozenset(scope))


def reported_of(units: Iterable[str], work_weight: int, written: int) -> Reported:
    return Reported(frozenset(units), work_weight, written)


def gate(plan: Plan, reported: Reported, *, live_scope: Iterable[str]) -> Verdict:
    """Decide whether the replace may proceed.  Pure; reads nothing."""
    if not plan.units:
        return Verdict(
            (
                Barrier(
                    UNREPORTED_UNIT,
                    "the plan covers no units; a replace with nothing to put in place "
                    "removes the old thing and supplies no new one",
                ),
            )
        )
    if plan.work_weight <= 0:
        raise ValueError("the plan's work weight must be positive")
    if reported.work_weight < 0 or reported.written < 0:
        raise ValueError("reported quantities must not be negative")

    live = frozenset(live_scope)
    barriers = []

    unreported = sorted(plan.units - reported.units)
    if unreported:
        barriers.append(
            Barrier(
                UNREPORTED_UNIT,
                "%d planned unit(s) were never reported on (%s); they neither "
                "succeeded nor failed, and a results-only check sees a clean set"
                % (len(unreported), ", ".join(unreported[:5])),
            )
        )

    unplanned = sorted(reported.units - plan.units)
    if unplanned:
        barriers.append(
            Barrier(
                UNPLANNED_UNIT,
                "%d reported unit(s) were not planned (%s)"
                % (len(unplanned), ", ".join(unplanned[:5])),
            )
        )

    if reported.work_weight != plan.work_weight:
        barriers.append(
            Barrier(
                WEIGHT_MISMATCH,
                "the plan weighs %d and the reported work weighs %d; every unit can "
                "report success while together covering less ground"
                % (plan.work_weight, reported.work_weight),
            )
        )

    if plan.scope != live:
        only_plan = sorted(plan.scope - live)
        only_live = sorted(live - plan.scope)
        parts = []
        if only_live:
            parts.append(
                "%d live element(s) the plan does not cover (%s) -- the replace would "
                "remove them" % (len(only_live), ", ".join(only_live[:5]))
            )
        if only_plan:
            parts.append(
                "%d planned element(s) not present live (%s)"
                % (len(only_plan), ", ".join(only_plan[:5]))
            )
        barriers.append(
            Barrier(
                SCOPE_NOT_EQUAL,
                "the planned scope and the live scope are not equal: %s. Subset is not "
                "sufficient here; equality is required in both directions"
                % "; ".join(parts),
            )
        )

    if reported.written != reported.work_weight:
        barriers.append(
            Barrier(
                WRITE_MISMATCH,
                "%d row(s) were written against %d reported; the report is what was "
                "checked and the write is what happened"
                % (reported.written, reported.work_weight),
            )
        )

    return Verdict(tuple(barriers))


def require_replaceable(
    plan: Plan, reported: Reported, *, live_scope: Iterable[str]
) -> Verdict:
    """Raise unless all four barriers are cleared."""
    verdict = gate(plan, reported, live_scope=live_scope)
    if not verdict.may_replace:
        raise ValueError(verdict.describe())
    return verdict
