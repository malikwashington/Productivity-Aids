"""Record what a transformation kept, dropped and altered, and recount it later.

Capability
    Build a per-unit ledger of what a transformation did to a corpus -- kept,
    dropped, altered, with a reason for every drop -- and verify it against the
    output, recounting rather than trusting the declared numbers.

Design problem
    Something transforms a corpus: extracts, converts, filters, redacts,
    flattens.  The output is then judged on its own terms -- it parses, it looks
    right, it has plausible volume -- and the question nobody can answer is what
    is not in it.

    Three distinct things have to be recorded, and collapsing them is the defect:

      * a drop without a reason is indistinguishable from a bug.  "412 of 3,000
        rows were dropped" is not information; "412 dropped: 400 outside the
        declared window, 12 unparseable" is.
      * an alteration is not a drop.  A record that survived with a field
        truncated or a value coerced is present in every count and wrong in a way
        no count shows.
      * the ledger's own numbers must be recomputed from the output, not
        asserted.  A ledger that states its counts and is never checked against
        the artifact is a second place for the same error to live, and the
        comfortable one to read.

    The reason vocabulary also has to be closed.  Free-text reasons cannot be
    counted, so a hundred drops become a hundred unique explanations and the
    ledger stops answering the question it exists for.

Shape
    Ledger(kept, dropped, altered, reasons)  -- reasons: {reason: count}
    record(outcomes, *, vocabulary) -> Ledger
    verify(ledger, *, observed_units) -> Report

    ``outcomes`` is a sequence of ``(unit_id, disposition, reason)``.  ``verify``
    recounts against the units actually present in the output.

Deliberately not
    Does not transform anything.  Does not accept a drop with no reason, or a
    reason outside the declared vocabulary.  Does not accept the ledger's own
    totals as evidence -- the kept count is checked against the observed output.
    Does no I/O.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 1.
    Observed where an extraction silently dropped a fifth of its input and the
    output passed every check applied to it.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple

KEPT = "kept"
DROPPED = "dropped"
ALTERED = "altered"

_DISPOSITIONS = (KEPT, DROPPED, ALTERED)

MISCOUNT = "miscount"
UNDECLARED_UNIT = "undeclared-unit"
MISSING_UNIT = "missing-unit"


class Outcome(NamedTuple):
    unit_id: str
    disposition: str
    reason: str = ""


class Ledger(NamedTuple):
    kept: Tuple[str, ...]
    dropped: Tuple[str, ...]
    altered: Tuple[str, ...]
    reasons: Mapping[str, int]

    @property
    def total_in(self) -> int:
        return len(self.kept) + len(self.dropped) + len(self.altered)

    @property
    def total_out(self) -> int:
        """Units expected in the output: kept plus altered.  An altered unit is present."""
        return len(self.kept) + len(self.altered)

    def describe(self) -> str:
        reasons = ", ".join(
            "%s: %d" % (reason, self.reasons[reason]) for reason in sorted(self.reasons)
        )
        return "%d in, %d out (%d kept, %d altered, %d dropped -- %s)" % (
            self.total_in,
            self.total_out,
            len(self.kept),
            len(self.altered),
            len(self.dropped),
            reasons or "no drops",
        )


class Defect(NamedTuple):
    kind: str
    subject: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    recounted_out: int

    @property
    def ok(self) -> bool:
        return not self.defects


def record(outcomes: Sequence[Outcome], *, vocabulary: Sequence[str]) -> Ledger:
    """Build the ledger, refusing an unreasoned or unvocabularised drop."""
    if not vocabulary:
        raise ValueError(
            "no reason vocabulary was declared; free-text reasons cannot be counted, "
            "so a hundred drops become a hundred unique explanations"
        )
    permitted = frozenset(vocabulary)

    kept, dropped, altered = [], [], []
    reasons: dict = {}
    seen = set()

    for outcome in outcomes:
        if outcome.unit_id in seen:
            raise ValueError("unit %r appears more than once" % outcome.unit_id)
        seen.add(outcome.unit_id)

        if outcome.disposition not in _DISPOSITIONS:
            raise ValueError(
                "unit %r carries disposition %r; expected one of %s"
                % (outcome.unit_id, outcome.disposition, ", ".join(_DISPOSITIONS))
            )

        if outcome.disposition == KEPT:
            if outcome.reason:
                raise ValueError(
                    "unit %r was kept and carries a reason; a reason belongs to a drop "
                    "or an alteration" % outcome.unit_id
                )
            kept.append(outcome.unit_id)
            continue

        if not outcome.reason:
            raise ValueError(
                "unit %r was %s with no reason; a drop without a reason is "
                "indistinguishable from a bug" % (outcome.unit_id, outcome.disposition)
            )
        if outcome.reason not in permitted:
            raise ValueError(
                "unit %r cites reason %r, which is not in the declared vocabulary (%s)"
                % (outcome.unit_id, outcome.reason, ", ".join(sorted(permitted)))
            )

        reasons[outcome.reason] = reasons.get(outcome.reason, 0) + 1
        (dropped if outcome.disposition == DROPPED else altered).append(outcome.unit_id)

    return Ledger(tuple(kept), tuple(dropped), tuple(altered), dict(reasons))


def verify(ledger: Ledger, *, observed_units: Iterable[str]) -> Report:
    """Recount the ledger against the units actually present in the output.

    The declared totals are not evidence about the artifact: they are a second
    place for the same error to live, and the comfortable one to read.
    """
    observed = set(observed_units)
    expected = set(ledger.kept) | set(ledger.altered)

    defects = []

    if len(observed) != ledger.total_out:
        defects.append(
            Defect(
                MISCOUNT,
                "<total>",
                "the ledger expects %d unit(s) in the output and %d were observed"
                % (ledger.total_out, len(observed)),
            )
        )

    dropped = set(ledger.dropped)

    # A dropped unit that turns up in the output IS accounted for by the ledger
    # -- as absent -- so it gets its own wording rather than the generic one.
    for unit in sorted(dropped & observed):
        defects.append(
            Defect(
                UNDECLARED_UNIT,
                unit,
                "the ledger says this was dropped and it is in the output",
            )
        )

    for unit in sorted(observed - expected - dropped):
        defects.append(
            Defect(
                UNDECLARED_UNIT,
                unit,
                "present in the output and not accounted for by the ledger at all",
            )
        )

    for unit in sorted(expected - observed):
        defects.append(
            Defect(
                MISSING_UNIT,
                unit,
                "the ledger says this survived and it is not in the output",
            )
        )

    return Report(tuple(defects), len(observed))


def require_fidelity(ledger: Ledger, *, observed_units: Iterable[str]) -> Report:
    """Raise when the output does not match the ledger."""
    report = verify(ledger, observed_units=observed_units)
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.subject, d.detail) for d in report.defects)
        raise ValueError("%s\n%s" % (ledger.describe(), lines))
    return report
