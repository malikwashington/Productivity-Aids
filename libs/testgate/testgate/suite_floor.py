"""Pin the number of cases a suite must actually run, per group.

Capability
    Compare the cases a suite reports having run against a committed floor, per
    group, and fail when a group shrinks or disappears -- including when the
    suite itself reports success.

Design problem
    A suite's green result says nothing about how much of it ran.  The ways a
    suite silently shrinks all report success:

      * a discovery pattern stops matching after a rename or a move;
      * a package loses the marker that made it importable, so a whole directory
        is skipped;
      * cases are marked skipped in bulk by an environment condition nobody
        notices is now always true;
      * a parametrised case's parameter list is generated and comes back empty.

    A single total is not enough protection.  A suite that loses forty cases from
    one module and gains forty elsewhere holds its total exactly, which is why
    the floor has to be per group.

    A floor also has a failure of its own: ratcheting it up automatically on
    every run means a run that shrank sets the new floor, and the pin drifts down
    behind the decay it was supposed to catch.  So raising a floor is an explicit
    act, and this reports the proposed raise rather than applying it.

Shape
    check(observed, floors, *, allow_new_groups=True) -> Report
    propose_floors(observed, floors) -> dict
    assert_floor(observed, floors, *, allow_new_groups=True) -> None

    A Report's ``verdict`` is the worst of its findings: shrunk and missing are FAIL,
    unpinned and empty are INCONCLUSIVE, and no finding is PASS.  Having no floors at
    all is the EMPTY finding: nothing was held to anything, so nothing was judged.

    ``observed`` and ``floors`` map a group name to a count.  A group present in
    the floors and absent from the observations is a MISSING finding, not a zero
    -- disappearing entirely is the worst case, not a neutral one.

Deliberately not
    Does not discover or run anything.  Does not raise a floor by itself -- it
    reports what a raise would be and leaves the commit to a person.  Does not
    accept a total in place of per-group counts.  Does not treat a skipped case
    as a run one: the caller is expected to pass executed counts, and the
    docstring says so because the distinction is the whole point.

Evidence
    Failure class 1 (silent success) and class 2 (a bound that does not bind).
    Observed where a test directory lost its package marker and the suite
    reported a clean run of the remaining third for weeks.
"""

from __future__ import annotations

from typing import Dict, Mapping, NamedTuple, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_count
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, worst

__all__ = ["SHRUNK", "MISSING", "UNPINNED", "EMPTY", "VERDICT_OF", "Finding", "Report", "check",
           "propose_floors", "assert_floor"]

SHRUNK = "shrunk"
MISSING = "missing"
UNPINNED = "unpinned"
EMPTY = "empty"

VERDICT_OF = {SHRUNK: FAIL, MISSING: FAIL, UNPINNED: INCONCLUSIVE, EMPTY: INCONCLUSIVE}


class Finding(NamedTuple):
    kind: str
    group: str
    observed: int
    floor: int
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    observed_total: int
    floor_total: int

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def verdict(self) -> str:
        if not self.findings:
            return PASS
        return worst(VERDICT_OF[f.kind] for f in self.findings)

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _counts(value: object, *, what: str, minimum: int) -> Dict[str, int]:
    """A mapping of group name to a whole count, or InputError."""
    if not isinstance(value, Mapping):
        raise InputError("%s maps a group name to a count, not %s" % (what, type(value).__name__))
    found = {}
    for group, count in value.items():
        if not isinstance(group, str) or not group.strip():
            raise InputError("%s names a group %r; a group is a non-blank name" % (what, group))
        found[group] = require_count(count, what="%s[%r]" % (what, group), minimum=minimum)
    return found


def check(
    observed: Mapping[str, int],
    floors: Mapping[str, int],
    *,
    allow_new_groups: bool = True,
) -> Report:
    """Compare executed case counts per group against the committed floors.

    ``observed`` must carry *executed* counts.  A skipped case did not run, and
    counting it here reinstates exactly the blindness the floor exists to remove.
    A floor is at least 1: a group pinned at zero holds nothing.  With no floors the one finding is
    EMPTY, whatever was observed.
    """
    seen = _counts(observed, what="observed", minimum=0)
    pinned = _counts(floors, what="floors", minimum=1)
    findings = []

    if not pinned:
        findings.append(
            Finding(
                EMPTY,
                "",
                0,
                0,
                "no floors were given, so no group was held to anything; a suite pinned to nothing "
                "can shrink to nothing without a finding",
            )
        )

    for group in sorted(pinned):
        floor = pinned[group]
        if group not in seen:
            findings.append(
                Finding(
                    MISSING,
                    group,
                    0,
                    floor,
                    "the group is pinned at %d and was not observed at all; a group "
                    "that disappears is the worst case, not a neutral one" % floor,
                )
            )
            continue
        count = seen[group]
        if count < floor:
            findings.append(
                Finding(
                    SHRUNK,
                    group,
                    count,
                    floor,
                    "ran %d case(s) against a floor of %d" % (count, floor),
                )
            )

    if not allow_new_groups:
        for group in sorted(seen):
            if group not in pinned:
                findings.append(
                    Finding(
                        UNPINNED,
                        group,
                        seen[group],
                        0,
                        "the group is observed but carries no floor, so it can shrink "
                        "to nothing without a finding",
                    )
                )

    return Report(
        tuple(findings),
        sum(seen.values()),
        sum(pinned.values()),
    )


def propose_floors(
    observed: Mapping[str, int], floors: Mapping[str, int]
) -> Dict[str, int]:
    """Return the floors a person could commit, never lowering an existing one.

    A floor that follows the observation downward is not a floor.  Lowering one
    is a deliberate act with a reason, so it is not offered here.  A group observed at zero is not
    offered a floor of zero.
    """
    seen = _counts(observed, what="observed", minimum=0)
    proposed = _counts(floors, what="floors", minimum=1)
    for group, count in seen.items():
        raised = max(count, proposed.get(group, 0))
        if raised:
            proposed[group] = raised
    return proposed


def assert_floor(
    observed: Mapping[str, int],
    floors: Mapping[str, int],
    *,
    allow_new_groups: bool = True,
) -> None:
    """Raise Unsatisfied when any pinned group shrank or vanished, or nothing was pinned."""
    report = check(observed, floors, allow_new_groups=allow_new_groups)
    if report.findings:
        lines = "\n".join(
            "  [%s] %s: %s" % (f.kind, f.group, f.detail) for f in report.findings
        )
        raise Unsatisfied(
            "the suite ran %d case(s) against a floor total of %d:\n%s"
            % (report.observed_total, report.floor_total, lines),
            verdict=report.verdict,
            result=report,
        )
