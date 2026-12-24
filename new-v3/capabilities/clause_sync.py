"""Keep N copies of one instruction in step by clause, not by bytes.

Capability
    One instruction exists in several copies that must agree on their binding
    clauses while legitimately differing in wording and surrounding context.  This
    declares the clauses that must hold, then checks each copy carries every one.

Design problem
    The obvious check is byte-identity: hash the copies, require them equal.  That
    works for a vendored helper and fails for an instruction, because the copies
    differ on purpose -- one is addressed to a reviewer, one to a build step, one
    to a newcomer.  Byte-identity on text that is meant to differ gets switched
    off within a week, and then nothing checks anything.

    The thing that must not drift is narrower than the text: the clauses.  If one
    copy says a bound is 30 days and another says 90, that is drift.  If one copy
    says it in two sentences and the other in a table, that is not.

    A clause check has its own failure: a clause declared in a way that matches
    anything, which then holds in every copy including the ones that lost it.  So
    a clause must be checked against a control -- text that must *not* satisfy it.

Shape
    Clause(name, pattern, antipattern=None)
    audit(copies, clauses) -> Report
    assert_in_step(copies, clauses) -> None

    ``copies`` maps a label to the copy's text.  A clause holds when its pattern
    matches and its antipattern -- the contradicting form -- does not.  A clause
    with no copies to check reports as unverified, not as holding.

Deliberately not
    Does not pin wording, formatting, ordering or length.  Does not edit a copy
    into line.  Does not declare the canonical copy -- there is none; every copy
    answers to the clauses, which is why this works when one copy is a table and
    another is prose.  Does not treat a missing copy as satisfied.

Evidence
    Failure class 2 (a bound that does not bind) and class 6 (trusting a channel
    that does not carry the guarantee).  Observed where a policy existed in four
    places, three had been updated and the fourth was the one the build read.
"""

from __future__ import annotations

import re
from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

HOLDS = "holds"
MISSING = "missing"
CONTRADICTED = "contradicted"
UNVERIFIED = "unverified"


class Clause(NamedTuple):
    name: str
    pattern: str
    antipattern: Optional[str] = None
    flags: int = re.IGNORECASE


class Observation(NamedTuple):
    clause: str
    copy_label: str
    status: str
    detail: str


class Report(NamedTuple):
    observations: Tuple[Observation, ...]

    @property
    def ok(self) -> bool:
        return all(o.status == HOLDS for o in self.observations)

    def failures(self) -> Tuple[Observation, ...]:
        return tuple(o for o in self.observations if o.status != HOLDS)


def audit(copies: Mapping[str, str], clauses: Sequence[Clause]) -> Report:
    """Check every clause against every copy."""
    observations = []

    if not copies:
        for clause in clauses:
            observations.append(
                Observation(
                    clause.name,
                    "<none>",
                    UNVERIFIED,
                    "no copies were supplied; a clause with nothing to check does not hold",
                )
            )
        return Report(tuple(observations))

    for clause in clauses:
        compiled = re.compile(clause.pattern, clause.flags)
        anti = re.compile(clause.antipattern, clause.flags) if clause.antipattern else None
        for label in sorted(copies):
            text = copies[label] or ""
            if anti is not None and anti.search(text):
                observations.append(
                    Observation(
                        clause.name,
                        label,
                        CONTRADICTED,
                        "the copy states the contradicting form of this clause",
                    )
                )
            elif compiled.search(text):
                observations.append(Observation(clause.name, label, HOLDS, "clause present"))
            else:
                observations.append(
                    Observation(clause.name, label, MISSING, "the copy does not carry this clause")
                )

    return Report(tuple(observations))


def validate_clauses(clauses: Sequence[Clause], *, control: str = "") -> None:
    """Raise if a clause is written so loosely that it holds against a control.

    The control is text that must not satisfy any clause -- an empty string by
    default.  A clause that matches it would hold in every copy, including the
    copies that have lost the clause entirely.
    """
    bad = []
    for clause in clauses:
        try:
            compiled = re.compile(clause.pattern, clause.flags)
        except re.error as exc:
            bad.append("%s: pattern does not compile (%s)" % (clause.name, exc))
            continue
        if compiled.search(control):
            bad.append(
                "%s: the pattern matches the control, so it would hold in a copy that "
                "lost the clause" % clause.name
            )
        if clause.antipattern:
            try:
                re.compile(clause.antipattern, clause.flags)
            except re.error as exc:
                bad.append("%s: antipattern does not compile (%s)" % (clause.name, exc))
    if bad:
        raise ValueError("clauses that cannot bind:\n%s" % "\n".join("  " + b for b in bad))


def assert_in_step(copies: Mapping[str, str], clauses: Sequence[Clause]) -> None:
    """Raise unless every clause holds in every copy."""
    validate_clauses(clauses)
    report = audit(copies, clauses)
    failures = report.failures()
    if failures:
        lines = "\n".join(
            "  %s in %s: %s (%s)" % (o.clause, o.copy_label, o.status, o.detail) for o in failures
        )
        raise ValueError("copies are out of step:\n%s" % lines)
