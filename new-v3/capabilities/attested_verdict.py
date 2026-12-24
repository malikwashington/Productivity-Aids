"""Attach the population a verdict was reached over, so an empty one cannot pass.

Capability
    Wrap a verdict together with the counts that produced it and refuse to report
    a pass when nothing was judged, when part of the population was unjudgeable,
    or when the counts do not add up.

Design problem
    A verdict is a word -- pass, fail, clean -- and the word travels without the
    population it was reached over.  Three separate failures ride on that:

      * the population was empty.  Nothing failed because nothing ran, and "no
        failures" is reported as a pass.  This is the single most common way a
        suite dies: the discovery glob stops matching and the gate stays green
        forever.
      * part of the population could not be judged -- the item errored, the
        evidence was unreachable, the comparison was not applicable -- and those
        items are dropped from the denominator, so a run that judged 4 of 400
        reports the same word as a run that judged 400.
      * the counts do not reconcile.  Judged plus unjudgeable does not equal
        eligible, which means at least one item was silently lost between
        discovery and judgement.

    The fix is not a stricter verdict word.  It is that the verdict must not be
    constructible without its population, and that the three cases above produce
    their own statuses rather than collapsing into the pass.

Shape
    Verdict(status, eligible, judged, unjudgeable, failed, detail)
    attest(*, eligible, judged, unjudgeable, failed, floor=1) -> Verdict

    Statuses: PASS, FAIL, EMPTY, INCOMPLETE, INCONSISTENT.  ``floor`` is the
    smallest judged population the caller will accept as a pass -- below it the
    verdict is EMPTY, not PASS.

Deliberately not
    Does not default any count.  Does not accept a verdict word from the caller:
    the word is derived from the counts, so it cannot disagree with them.  Does
    not treat an unjudgeable item as a pass or as a failure -- it is its own
    thing, and hiding it in either direction is the defect.  Does not sample.

Evidence
    Failure class 1 (silent success) and class 3 (evidence that does not describe
    what shipped).  Observed where a rollup over an empty list returned the best
    possible verdict, and where a coverage percentage was computed over only the
    items that could be measured.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

PASS = "pass"
FAIL = "fail"
EMPTY = "empty"
INCOMPLETE = "incomplete"
INCONSISTENT = "inconsistent"


class Verdict(NamedTuple):
    status: str
    eligible: int
    judged: int
    unjudgeable: int
    failed: int
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == PASS

    @property
    def coverage(self) -> Optional[float]:
        """Judged over eligible, or None when there was nothing eligible.

        None is the honest answer: a percentage over an empty population is not
        100%, and reporting it as 100% is the failure this exists to prevent.
        """
        if self.eligible <= 0:
            return None
        return self.judged / self.eligible

    def describe(self) -> str:
        return "%s: %d judged of %d eligible (%d unjudgeable, %d failed) -- %s" % (
            self.status,
            self.judged,
            self.eligible,
            self.unjudgeable,
            self.failed,
            self.detail,
        )


def attest(
    *,
    eligible: int,
    judged: int,
    unjudgeable: int,
    failed: int,
    floor: int = 1,
) -> Verdict:
    """Derive a verdict from its population.  Every count is required."""
    for name, value in (
        ("eligible", eligible),
        ("judged", judged),
        ("unjudgeable", unjudgeable),
        ("failed", failed),
        ("floor", floor),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError("%s must be a non-negative integer, got %r" % (name, value))

    if failed > judged:
        return Verdict(
            INCONSISTENT,
            eligible,
            judged,
            unjudgeable,
            failed,
            "%d failed but only %d were judged" % (failed, judged),
        )

    if judged + unjudgeable != eligible:
        return Verdict(
            INCONSISTENT,
            eligible,
            judged,
            unjudgeable,
            failed,
            "%d judged plus %d unjudgeable does not reconcile with %d eligible; "
            "at least one item was lost between discovery and judgement"
            % (judged, unjudgeable, eligible),
        )

    if judged < floor:
        return Verdict(
            EMPTY,
            eligible,
            judged,
            unjudgeable,
            failed,
            "only %d item(s) were judged against a floor of %d; nothing failed "
            "because nothing ran" % (judged, floor),
        )

    if failed:
        return Verdict(
            FAIL,
            eligible,
            judged,
            unjudgeable,
            failed,
            "%d of %d judged item(s) failed" % (failed, judged),
        )

    if unjudgeable:
        return Verdict(
            INCOMPLETE,
            eligible,
            judged,
            unjudgeable,
            failed,
            "%d judged item(s) passed, but %d of %d eligible could not be judged"
            % (judged, unjudgeable, eligible),
        )

    return Verdict(
        PASS,
        eligible,
        judged,
        unjudgeable,
        failed,
        "every one of the %d eligible item(s) was judged and passed" % eligible,
    )


def require_pass(verdict: Verdict) -> None:
    """Raise unless the verdict is a full pass over a real population."""
    if not verdict.ok:
        raise ValueError(verdict.describe())
