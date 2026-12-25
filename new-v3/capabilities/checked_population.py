"""Capability: refuse a check that discovered too little to prove anything, and pin the POPULATION so
adding a subject forces a decision.

Design problem:
    Two halves of one failure, and the second is the one nobody builds.

    **The floor.** A scanner that found no files, a job that read no rows, a sweep that fetched no
    pages, an agent loop that examined nothing -- each reports success, because it found no problems.
    Zero findings over zero subjects is indistinguishable in the output from zero findings over
    thousands, and the empty case is faster, so it survives in CI precisely because nobody waits on
    it. A committed floor fixes this: the check declares the least number of subjects that would make
    its verdict meaningful, and discovering fewer is a failure, not a pass. The floor is a constant to
    be raised deliberately and never lowered to go green -- lowering it is the fix that removes the
    protection.

    **The census.** The floor catches the collapse to zero. It does nothing about the subject that was
    never added. A new environment, a new tenant, a new module, a new rule appears -- the scanner's
    glob does not match it, or its evidence file was never written -- and the check keeps passing over
    the old population, now incomplete. Nothing anywhere says "there are eleven of these and you have
    evidence for ten", because the denominator is derived from whatever was discovered. Pinning the
    expected set inverts that: the population is declared, and a difference in either direction stops
    the run. A new subject forces someone to add evidence or waive it with a reason; a subject that
    disappeared forces someone to confirm it was meant to.

    Both numbers belong in the output even when the check passes. A log line that reads "OK: 0 bad"
    tells a reader nothing; "OK: 412 checked, 0 bad" tells them the check ran. The denominator is the
    evidence, and printing only the numerator is how a silent zero survives review.

Shape:
    Vacuous                                        -- the check could not have found anything
    CensusChanged                                  -- carries .added and .removed
    checked(name, items, *, floor, reason) -> list
    census(name, found, *, expected) -> None
    report(name, items, failures, *, skipped=0) -> str

Deliberately not:
    - It does not scan, discover or know what a finding is. It guards the denominator; finding things
      is the caller's.
    - It never defaults a floor to zero, and there is no default at all -- a floor nobody chose is a
      floor nobody will raise.
    - It does not waive. A subject that should not be checked is removed from `expected` with a
      comment in the source, where review sees it; a runtime waiver list would drift silently.
    - It does not print. `report` returns the line so the caller logs it with its own correlation id.

Evidence:
    Failure class 1 (something that did not run reporting success) and class 5. Named in two
    independent surveys as the kit's most urgent gap, with the observation that the floor primitive
    exists in one corner of the estate and is imported by none of the scanners -- the finding being
    that this guard does not propagate as a habit. The census half existed nowhere, in either
    direction.
"""
from __future__ import annotations

from typing import Iterable, List, Sequence, Set

__all__ = ["Vacuous", "CensusChanged", "checked", "census", "report"]


class Vacuous(AssertionError):
    """The check could not have found anything. Not a pass.

    An AssertionError subclass because it reports that the check itself is broken rather than that the
    subject is -- the fix is to the scanner or the floor, never to the thing being scanned.
    """


class CensusChanged(Vacuous):
    """The set of subjects is not the declared set.

    `.added` are subjects nobody has recorded a decision for; `.removed` are declared subjects that
    have gone. A subclass of Vacuous because the consequence is the same: the verdict covers a
    population that is not the one anyone agreed on.
    """

    def __init__(self, name: str, added: Sequence[str], removed: Sequence[str]) -> None:
        self.added = list(added)
        self.removed = list(removed)
        parts = []
        if self.added:
            parts.append(f"new: {', '.join(self.added)}")
        if self.removed:
            parts.append(f"gone: {', '.join(self.removed)}")
        super().__init__(
            f"{name}: the population is not the declared one ({'; '.join(parts)}). "
            "Record evidence for each new subject, or remove it from the expected set with a reason."
        )


def checked(name: str, items: Iterable, *, floor: int, reason: str) -> List:
    """Return `items` as a list, or raise Vacuous when fewer than `floor` were discovered.

    `floor` is a committed constant: the number of subjects below which this check proves nothing.
    `reason` says why that number -- "the estate has had at least 40 workflows since 2026" -- so the
    next person to hit the floor knows whether the right response is to fix the discovery or to move
    the floor.

    A floor of zero is refused. It is the same as having no floor, and a floor that can be zero will
    be set to zero by whoever is trying to get a red build green.
    """
    if floor < 1:
        raise ValueError(
            f"{name}: floor must be at least 1; a floor of zero accepts a check that examined "
            "nothing, which is the failure this exists to catch"
        )
    if not reason:
        raise ValueError(
            f"{name}: give a reason for the floor, so the next person knows whether to fix the "
            "discovery or move the number"
        )
    found = list(items)
    if len(found) < floor:
        raise Vacuous(
            f"{name}: discovered {len(found)} subject(s), floor is {floor} ({reason}). "
            "Nothing was checked; treat this as a failure, not a pass."
        )
    return found


def census(name: str, found: Iterable[str], *, expected: Sequence[str]) -> None:
    """Require that the discovered subjects are exactly the declared ones.

    Raises CensusChanged on any difference, in either direction. Both directions matter: an extra
    subject is one nobody has a verdict for, and a missing one is either a deletion nobody confirmed
    or a discovery that silently stopped working.

    This is the half that catches the subject that was never added -- which the floor cannot see,
    because the population it collapsed from was never written down.
    """
    have: Set[str] = {str(item) for item in found}
    want: Set[str] = {str(item) for item in expected}
    if not want:
        raise ValueError(
            f"{name}: expected must list the subjects this check covers; an empty expected set "
            "makes the census vacuous"
        )
    if have != want:
        raise CensusChanged(name, sorted(have - want), sorted(want - have))


def report(name: str, items: Sequence, failures: Sequence, *, skipped: int = 0) -> str:
    """The result line, always carrying the denominator.

    Returned rather than printed so the caller attaches its own correlation id and log level. The
    denominator is not optional: "OK: 0 bad" and "OK: 412 checked, 0 bad" look the same to a passing
    build and completely different to a reader, and the first is how a silent zero survives review.
    """
    verdict = "FAIL" if failures else "OK"
    tail = f", {skipped} skipped" if skipped else ""
    return f"{verdict} {name}: {len(items)} checked, {len(failures)} bad{tail}"
