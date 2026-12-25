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

SHRUNK = "shrunk"
MISSING = "missing"
UNPINNED = "unpinned"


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

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def check(
    observed: Mapping[str, int],
    floors: Mapping[str, int],
    *,
    allow_new_groups: bool = True,
) -> Report:
    """Compare executed case counts per group against the committed floors.

    ``observed`` must carry *executed* counts.  A skipped case did not run, and
    counting it here reinstates exactly the blindness the floor exists to remove.
    """
    findings = []

    for group in sorted(floors):
        floor = floors[group]
        if group not in observed:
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
        count = observed[group]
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
        for group in sorted(observed):
            if group not in floors:
                findings.append(
                    Finding(
                        UNPINNED,
                        group,
                        observed[group],
                        0,
                        "the group is observed but carries no floor, so it can shrink "
                        "to nothing without a finding",
                    )
                )

    return Report(
        tuple(findings),
        sum(observed.values()),
        sum(floors.values()),
    )


def propose_floors(
    observed: Mapping[str, int], floors: Mapping[str, int]
) -> Dict[str, int]:
    """Return the floors a person could commit, never lowering an existing one.

    A floor that follows the observation downward is not a floor.  Lowering one
    is a deliberate act with a reason, so it is not offered here.
    """
    proposed = dict(floors)
    for group, count in observed.items():
        proposed[group] = max(count, floors.get(group, 0))
    return proposed


def assert_floor(
    observed: Mapping[str, int],
    floors: Mapping[str, int],
    *,
    allow_new_groups: bool = True,
) -> None:
    """Raise when any pinned group shrank or vanished."""
    report = check(observed, floors, allow_new_groups=allow_new_groups)
    if report.findings:
        lines = "\n".join(
            "  [%s] %s: %s" % (f.kind, f.group, f.detail) for f in report.findings
        )
        raise ValueError(
            "the suite ran %d case(s) against a floor total of %d:\n%s"
            % (report.observed_total, report.floor_total, lines)
        )
