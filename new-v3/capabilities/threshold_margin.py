"""Load thresholds that refuse a margin of one, an empty table, or a code default.

Capability
    Load a table of named thresholds with their margins, refusing a margin at or
    below 1, an empty table, and any fall-back to an unvalidated default in code;
    and offer a propose-to-review path for a change rather than applying one.

Design problem
    A threshold with no margin is a coin toss at its own boundary.  A value right
    at the limit is measured differently by two implementations, two rounding
    modes, or two moments, so a bound without a margin produces alternating
    verdicts on unchanged data -- and the usual response is to widen the
    threshold itself, losing the bound.

    A margin of exactly 1 reads as a margin and is not one: for an integer
    quantity it is the smallest possible difference, so it admits the adjacent
    value, which is the case a margin exists to exclude.

    Two loading failures do the rest of the damage:

      * an empty table.  No thresholds means nothing is bounded, and a loader
        that returns an empty mapping lets every check pass vacuously.
      * a default in code.  When the table is missing or a key is absent, falling
        back to a literal means the configured value and the effective value
        differ, and the configured one is the one everybody reads.

    Changes need a proposal path for the same reason: a threshold quietly updated
    by a tool is a threshold nobody agreed to.

Shape
    Threshold(name, value, margin)
    load(table) -> {name: Threshold}
    evaluate(value, threshold) -> Evaluation
    propose(current, name, new_value, *, reason, by) -> Proposal

    Evaluations: WITHIN, BREACHED, IN_MARGIN.

Deliberately not
    Does not default a threshold or a margin.  Does not read a file -- the table
    is supplied, so the refusal cannot be bypassed by a loader that silently
    finds nothing.  Does not apply a proposal.  Does not widen a threshold.

Evidence
    Failure class 2 (a bound that does not bind).  Observed as a margin of one on
    an integer quantity, and as a code default that differed from the configured
    value for two releases.
"""

from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Optional

WITHIN = "within"
IN_MARGIN = "in-margin"
BREACHED = "breached"


class Threshold(NamedTuple):
    name: str
    value: float
    margin: float


class Evaluation(NamedTuple):
    state: str
    threshold: str
    observed: float
    reason: str

    @property
    def ok(self) -> bool:
        return self.state == WITHIN

    @property
    def decisive(self) -> bool:
        """False in the margin: the result is not stable enough to act on."""
        return self.state in (WITHIN, BREACHED)


class Proposal(NamedTuple):
    name: str
    current_value: float
    proposed_value: float
    reason: str
    proposed_by: str

    def describe(self) -> str:
        direction = "loosen" if self.proposed_value > self.current_value else "tighten"
        return "%s %s from %g to %g (%s), proposed by %s" % (
            direction,
            self.name,
            self.current_value,
            self.proposed_value,
            self.reason,
            self.proposed_by,
        )


def load(table: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Threshold]:
    """Load and validate a threshold table.

    Refuses an empty table and any margin at or below 1.  There is no fall-back
    to a default in code: the configured value and the effective value must be
    the same thing, because the configured one is what everybody reads.
    """
    if not table:
        raise ValueError(
            "the threshold table is empty; nothing is bounded, and every check "
            "passes vacuously"
        )

    loaded = {}
    for name in sorted(table):
        entry = table[name]
        if "value" not in entry:
            raise ValueError("threshold %r declares no value" % name)
        if "margin" not in entry:
            raise ValueError(
                "threshold %r declares no margin; a bound without one produces "
                "alternating verdicts on unchanged data" % name
            )
        value = float(entry["value"])
        margin = float(entry["margin"])
        if margin <= 1:
            raise ValueError(
                "threshold %r declares a margin of %g; a margin of 1 or less is the "
                "smallest possible difference on an integer quantity, so it admits the "
                "adjacent value -- which is the case a margin exists to exclude"
                % (name, margin)
            )
        if margin >= abs(value) and value != 0:
            raise ValueError(
                "threshold %r has a margin (%g) as large as its value (%g); the margin "
                "has swallowed the bound" % (name, margin, value)
            )
        loaded[name] = Threshold(name, value, margin)
    return loaded


def get(thresholds: Mapping[str, Threshold], name: str) -> Threshold:
    """Fetch a threshold, raising rather than falling back to a literal."""
    try:
        return thresholds[name]
    except KeyError:
        raise ValueError(
            "threshold %r is not configured; refusing to fall back to a value in code, "
            "because then the configured value and the effective value differ and the "
            "configured one is what everybody reads" % name
        ) from None


def evaluate(observed: float, threshold: Threshold) -> Evaluation:
    """Compare an observation against a threshold and its margin."""
    if observed > threshold.value + threshold.margin:
        return Evaluation(
            BREACHED,
            threshold.name,
            observed,
            "%g exceeds %g by more than the %g margin"
            % (observed, threshold.value, threshold.margin),
        )
    if observed > threshold.value - threshold.margin:
        return Evaluation(
            IN_MARGIN,
            threshold.name,
            observed,
            "%g is within the %g margin of %g; the result is not stable enough to act "
            "on, and widening the threshold would lose the bound"
            % (observed, threshold.margin, threshold.value),
        )
    return Evaluation(
        WITHIN,
        threshold.name,
        observed,
        "%g is clear of %g by more than the %g margin"
        % (observed, threshold.value, threshold.margin),
    )


def propose(
    thresholds: Mapping[str, Threshold],
    name: str,
    new_value: float,
    *,
    reason: str,
    by: str,
) -> Proposal:
    """Propose a change for review.  Nothing is applied.

    A threshold quietly updated by a tool is a threshold nobody agreed to.
    """
    current = get(thresholds, name)
    if not reason.strip():
        raise ValueError("a threshold change must state why")
    if not by.strip():
        raise ValueError("a threshold change must name who proposed it")
    if new_value == current.value:
        raise ValueError("the proposed value equals the current one")
    return Proposal(name, current.value, float(new_value), reason.strip(), by.strip())
