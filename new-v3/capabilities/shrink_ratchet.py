"""A set that may only shrink, checked against the source, with its bypasses declared.

Capability
    Enforce that a declared set -- permitted exceptions, allowed patterns, legacy
    paths -- only ever gets smaller; verify that the set parsed from source equals
    the runtime object; fail loudly when the set cannot be read; and require any
    bypass to be named.

Design problem
    A set of exceptions is only ever meant to shrink.  Nothing enforces that, so
    it grows: each addition is individually reasonable, and the set that was
    supposed to be a transitional measure becomes the configuration.

    A ratchet on the count alone does not hold, because the additions arrive
    alongside removals -- the count stays flat while the membership turns over,
    and the thing that was permitted last month is still permitted under a
    different name.  So the check is on membership, not size.

    Two implementation properties decide whether the ratchet can be trusted:

      * the parsed set must equal the runtime object.  A ratchet that reads the
        source while the program builds the set some other way -- a conditional, a
        merge, an environment override -- is checking a different set from the one
        in force.
      * an unreadable set must fail loudly.  A parse error that yields an empty
        set reads as "nothing permitted", which passes every shrink check and
        passes nothing at runtime.

    And bypasses exist.  Pretending otherwise means they are undocumented rather
    than absent, so they are declared and counted.

Shape
    check(previous, current, *, parsed, runtime, bypasses=()) -> Report

Deliberately not
    Does not read source or import anything -- both the parsed and the runtime
    sets are supplied, which is what lets them be compared.  Does not permit an
    addition, even a reasonable one.  Does not treat an unreadable set as empty.
    Does not hide a bypass.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where a flat count
    hid a complete turnover of membership, and where a parse failure produced an
    empty set that passed every check.
"""

from __future__ import annotations

from typing import FrozenSet, Iterable, NamedTuple, Optional, Sequence, Tuple

ADDED_MEMBER = "added-member"
PARSE_RUNTIME_MISMATCH = "parse-runtime-mismatch"
UNREADABLE = "unreadable-set"
UNDECLARED_BYPASS = "undeclared-bypass"


class Defect(NamedTuple):
    kind: str
    member: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    removed: Tuple[str, ...]
    size_before: int
    size_after: int
    declared_bypasses: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)

    def describe(self) -> str:
        return "%d -> %d member(s), %d removed, %d declared bypass(es)" % (
            self.size_before,
            self.size_after,
            len(self.removed),
            len(self.declared_bypasses),
        )


def check(
    previous: Iterable[str],
    current: Optional[Iterable[str]],
    *,
    parsed: Optional[Iterable[str]] = None,
    runtime: Optional[Iterable[str]] = None,
    bypasses: Sequence[str] = (),
    known_bypasses: Sequence[str] = (),
) -> Report:
    """Check that the set only shrank, and that what was parsed is what runs.

    ``current=None`` means the set could not be read, which is a defect rather
    than an empty set -- an empty set passes every shrink check and permits
    nothing at runtime.
    """
    before: FrozenSet[str] = frozenset(previous)

    if current is None:
        return Report(
            (
                Defect(
                    UNREADABLE,
                    "<set>",
                    "the current set could not be read; an unreadable set is not an "
                    "empty one, and an empty one passes every shrink check",
                ),
            ),
            (),
            len(before),
            0,
            tuple(bypasses),
        )

    after: FrozenSet[str] = frozenset(current)
    defects = []

    for member in sorted(after - before):
        defects.append(
            Defect(
                ADDED_MEMBER,
                member,
                "added to a set that may only shrink; each addition is individually "
                "reasonable, which is how a transitional measure becomes the "
                "configuration",
            )
        )

    if parsed is not None and runtime is not None:
        parsed_set = frozenset(parsed)
        runtime_set = frozenset(runtime)
        if parsed_set != runtime_set:
            only_parsed = sorted(parsed_set - runtime_set)
            only_runtime = sorted(runtime_set - parsed_set)
            defects.append(
                Defect(
                    PARSE_RUNTIME_MISMATCH,
                    "<set>",
                    "the set read from source and the set in force differ (source only: "
                    "%s; runtime only: %s); a ratchet on the wrong set checks nothing"
                    % (", ".join(only_parsed) or "none", ", ".join(only_runtime) or "none"),
                )
            )

    declared = frozenset(bypasses)
    for bypass in sorted(declared - frozenset(known_bypasses)):
        defects.append(
            Defect(
                UNDECLARED_BYPASS,
                bypass,
                "a bypass is in use that the contract does not name; pretending "
                "bypasses do not exist makes them undocumented rather than absent",
            )
        )

    return Report(
        tuple(defects),
        tuple(sorted(before - after)),
        len(before),
        len(after),
        tuple(sorted(declared)),
    )


def assert_shrink_only(
    previous: Iterable[str],
    current: Optional[Iterable[str]],
    *,
    parsed: Optional[Iterable[str]] = None,
    runtime: Optional[Iterable[str]] = None,
    bypasses: Sequence[str] = (),
    known_bypasses: Sequence[str] = (),
) -> Report:
    """Raise when the set grew, could not be read, or does not match what runs."""
    report = check(
        previous,
        current,
        parsed=parsed,
        runtime=runtime,
        bypasses=bypasses,
        known_bypasses=known_bypasses,
    )
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.member, d.detail) for d in report.defects)
        raise ValueError("%s\n%s" % (report.describe(), lines))
    return report
