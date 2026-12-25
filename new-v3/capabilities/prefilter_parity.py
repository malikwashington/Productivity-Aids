"""Prove a cheap pre-filter in front of an expensive gate is a true superset.

Capability
    A pre-filter decides which items reach an expensive gate.  This proves, on a
    declared sample, that the pre-filter admits everything the gate would have
    flagged -- and fails when it does not, instead of reporting the saving.

Design problem
    Putting a cheap filter in front of an expensive gate changes the gate's
    effective scope.  The reported numbers do not change: the gate still says
    "0 findings in 40 items examined", and nobody notices the population went
    from 4,000 to 40.  A filter that drops a flaggable item converts a finding
    into a saving, and the saving is the number that gets reported upward.

    The filter only needs one property: it must be a superset of the gate's
    positives.  It may admit items the gate then clears -- that is just wasted
    work.  It must never exclude an item the gate would have flagged.

    Proving that requires running the gate on items the filter *rejected*, which
    is the work the filter existed to avoid.  So the proof runs on a declared
    sample, and the sample size is part of the verdict: a parity claim over three
    items is not a parity claim.

Shape
    check_parity(items, *, prefilter, gate, min_sample=None) -> Report

    ``prefilter`` and ``gate`` are callables returning truthy for "flag this".
    The gate is run on every item in ``items`` -- the sample -- and the pre-filter
    on all of them, so a leak is found by construction rather than by sampling
    the admitted side only.  ``min_sample`` raises when the sample is too small to
    support the claim.

Deliberately not
    Does not run on production volume -- the caller chooses the sample, and the
    sample is reported alongside the verdict so the claim is bounded by it.  Does
    not fix the pre-filter.  Does not treat "the pre-filter admitted more than
    the gate flagged" as a defect: over-admission is cost, not incorrectness.
    Does not report a saving.

Evidence
    Failure class 2 (a bound that does not bind) and class 3 (evidence that does
    not describe what shipped).  Observed where a path-based pre-filter in front
    of a content scan cut the scanned population by two orders of magnitude and
    the scan kept reporting its own count as coverage.
"""

from __future__ import annotations

from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")

PROVEN = "proven"
LEAKING = "leaking"
UNDERSAMPLED = "undersampled"


class Leak(NamedTuple):
    item: object
    detail: str


class Report(NamedTuple):
    status: str
    sample_size: int
    admitted: int
    gate_positives: int
    leaks: Tuple[Leak, ...]
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == PROVEN

    @property
    def over_admitted(self) -> int:
        """Items the pre-filter admitted that the gate then cleared: cost, not a defect."""
        return self.admitted - (self.gate_positives - len(self.leaks))


def check_parity(
    items: Sequence[T],
    *,
    prefilter: Callable[[T], bool],
    gate: Callable[[T], bool],
    min_sample: Optional[int] = None,
) -> Report:
    """Run both the pre-filter and the gate over the whole sample and compare.

    The gate runs on rejected items too.  That is the expense this check exists
    to pay, once, on a bounded sample -- and the only way the leak can be found
    rather than assumed.
    """
    sample = list(items)
    admitted = 0
    positives = 0
    leaks: List[Leak] = []

    for item in sample:
        passes_filter = bool(prefilter(item))
        flagged_by_gate = bool(gate(item))
        if passes_filter:
            admitted += 1
        if flagged_by_gate:
            positives += 1
            if not passes_filter:
                leaks.append(
                    Leak(
                        item,
                        "the gate flags this item and the pre-filter excludes it, so the "
                        "finding becomes a saving",
                    )
                )

    if leaks:
        return Report(
            LEAKING,
            len(sample),
            admitted,
            positives,
            tuple(leaks),
            "%d of %d gate positive(s) never reach the gate" % (len(leaks), positives),
        )

    if min_sample is not None and len(sample) < min_sample:
        return Report(
            UNDERSAMPLED,
            len(sample),
            admitted,
            positives,
            (),
            "no leak in %d item(s), but %d were required to support a parity claim"
            % (len(sample), min_sample),
        )

    return Report(
        PROVEN,
        len(sample),
        admitted,
        positives,
        (),
        "the pre-filter admitted every one of the %d gate positive(s) in a sample of %d"
        % (positives, len(sample)),
    )


def assert_superset(
    items: Sequence[T],
    *,
    prefilter: Callable[[T], bool],
    gate: Callable[[T], bool],
    min_sample: Optional[int] = None,
) -> Report:
    """Raise unless parity is proven on a large enough sample."""
    report = check_parity(items, prefilter=prefilter, gate=gate, min_sample=min_sample)
    if not report.ok:
        raise ValueError("pre-filter parity not proven: %s" % report.reason)
    return report
