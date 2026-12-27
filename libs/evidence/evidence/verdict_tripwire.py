"""Prove an optimisation to a gate changed no verdict, and widened only safely.

Capability
    Run a corpus of inputs through a slow reference gate and a fast replacement,
    compare verdicts case by case, and classify each disagreement by direction --
    because one direction is a widening nobody minds and the other is a hole.

Design problem
    A gate gets slow, so somebody adds a fast path.  The change is then justified
    by timing, and nothing establishes the only property that matters: that the
    fast path reaches the same verdict.

    Comparing verdicts is not enough on its own, because not all disagreements
    are equal and lumping them together makes the result unusable:

      * deny becoming allow is a hole.  Something the gate refused now passes.
      * ask becoming allow removes a human from a decision they were in.
      * allow becoming ask or deny is a tightening -- noisy, often unwanted, but
        it cannot let anything through.

    Counting a tightening alongside a hole produces a mismatch number that is
    either ignored (because most of it is harmless) or blocks the work (because
    some of it is not).  So the comparison has to report the direction.

    There is one more property worth asserting, and it is the one that makes a
    fast path fast: on a benign input the expensive machinery is not entered at
    all.  A fast path that still spawns the subprocess it was meant to avoid
    passes every verdict comparison and delivers nothing, so the count of
    expensive operations is part of the proof.

Shape
    compare(cases, *, reference, candidate, order) -> Report

    ``order`` ranks the verdicts from most permissive to most restrictive, so the
    direction of each disagreement can be named.  A Report carries holes,
    tightenings, the case count, and the per-case verdict pair for each
    disagreement.

    A Report's ``.verdict`` is FAIL when a hole was found, UNREADABLE when a gate
    crashed, INCONCLUSIVE when there were no cases, and PASS otherwise -- a
    tightening is reported and does not fail.  ``safe`` is False for zero cases:
    a replacement proven against nothing is not proven (b3 13).

Deliberately not
    Does not time anything -- the speed is not the claim in question.  Does not
    sample: the corpus is the corpus, and a sampled equivalence proof is not one.
    Does not treat an exception from either gate as a verdict; a case where
    either side raised is its own class, because a crash is not an answer.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where a fast path
    added in front of a guard turned several deny verdicts into allows, and the
    change was reviewed on its timing numbers.
"""

from __future__ import annotations

from typing import Any, Callable, List, NamedTuple, Sequence, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_count, require_sequence_not_str, require_unique_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, UNREADABLE, worst

__all__ = ["HOLE", "TIGHTENING", "ERRORED", "VERDICT_OF", "Disagreement", "Report", "Loosened", "TooExpensive", "Counter",
           "compare", "assert_no_loosening"]

HOLE = "hole"
TIGHTENING = "tightening"
ERRORED = "errored"

# A tightening is reported, and does not fail the comparison.
VERDICT_OF = {HOLE: FAIL, TIGHTENING: PASS, ERRORED: UNREADABLE}


class Loosened(Unsatisfied):
    """The candidate loosened a verdict, crashed, or was compared on no case. `.result` is the Report."""


class TooExpensive(Unsatisfied):
    """A fast path performed more of the expensive operation than its limit."""


class Disagreement(NamedTuple):
    kind: str
    case: Any
    reference_verdict: Any
    candidate_verdict: Any
    detail: str


class Report(NamedTuple):
    disagreements: Tuple[Disagreement, ...]
    cases: int
    agreed: int

    @property
    def holes(self) -> Tuple[Disagreement, ...]:
        return tuple(d for d in self.disagreements if d.kind == HOLE)

    @property
    def tightenings(self) -> Tuple[Disagreement, ...]:
        return tuple(d for d in self.disagreements if d.kind == TIGHTENING)

    @property
    def errors(self) -> Tuple[Disagreement, ...]:
        return tuple(d for d in self.disagreements if d.kind == ERRORED)

    @property
    def safe(self) -> bool:
        """True when cases were compared, nothing was loosened and nothing crashed.

        A tightening does not make a replacement unsafe -- it makes it noisy, and
        that is a judgement for the caller rather than a verdict here.  Zero cases
        compared nothing, so they are not safe.
        """
        return self.cases > 0 and not self.holes and not self.errors

    @property
    def verdict(self) -> str:
        found = [PASS]
        if self.holes:
            found.append(FAIL)
        if self.errors:
            found.append(UNREADABLE)
        if self.cases == 0:
            found.append(INCONCLUSIVE)
        return worst(found)

    @property
    def identical(self) -> bool:
        return not self.disagreements


def _call(gate: Callable[[Any], Any], case: Any):
    try:
        return gate(case), None
    except Exception as exc:  # noqa: BLE001 -- a crash is not a verdict
        return None, "%s: %s" % (type(exc).__name__, exc)


def _ranked(verdict: Any, rank: dict) -> bool:
    try:
        return verdict in rank
    except TypeError:  # an unhashable verdict is in no order
        return False


def compare(
    cases: Sequence[Any],
    *,
    reference: Callable[[Any], Any],
    candidate: Callable[[Any], Any],
    order: Sequence[Any],
) -> Report:
    """Run every case through both gates and classify each disagreement.

    ``order`` runs from most permissive to most restrictive.  A candidate verdict
    further toward the permissive end than the reference is a hole; further
    toward the restrictive end is a tightening.
    """
    corpus = require_sequence_not_str(cases, what="cases")
    if not callable(reference) or not callable(candidate):
        raise InputError("reference and candidate must be callables")
    ranking = require_unique_names(require_sequence_not_str(order, what="order"), what="order", name_of=repr)
    if len(ranking) < 2:
        raise InputError(
            "the verdict order needs at least two values; with one verdict no "
            "disagreement has a direction"
        )
    try:
        rank = {verdict: index for index, verdict in enumerate(ranking)}
    except TypeError as exc:
        raise InputError("the verdict order must hold hashable verdicts: %s" % exc)
    if len(rank) != len(ranking):
        raise InputError("the verdict order repeats a value")

    disagreements: List[Disagreement] = []
    agreed = 0

    for case in corpus:
        reference_verdict, reference_error = _call(reference, case)
        candidate_verdict, candidate_error = _call(candidate, case)

        if reference_error or candidate_error:
            disagreements.append(
                Disagreement(
                    ERRORED,
                    case,
                    reference_verdict,
                    candidate_verdict,
                    "reference %s / candidate %s; a crash is not an answer"
                    % (reference_error or "ok", candidate_error or "ok"),
                )
            )
            continue

        if reference_verdict == candidate_verdict:
            agreed += 1
            continue

        for verdict in (reference_verdict, candidate_verdict):
            if not _ranked(verdict, rank):
                raise InputError(
                    "verdict %r is not in the declared order; a verdict with no rank "
                    "has no direction" % (verdict,)
                )

        if rank[candidate_verdict] < rank[reference_verdict]:
            disagreements.append(
                Disagreement(
                    HOLE,
                    case,
                    reference_verdict,
                    candidate_verdict,
                    "the reference said %r and the candidate said %r, which is more "
                    "permissive" % (reference_verdict, candidate_verdict),
                )
            )
        else:
            disagreements.append(
                Disagreement(
                    TIGHTENING,
                    case,
                    reference_verdict,
                    candidate_verdict,
                    "the reference said %r and the candidate said %r, which is more "
                    "restrictive" % (reference_verdict, candidate_verdict),
                )
            )

    return Report(tuple(disagreements), len(corpus), agreed)


class Counter:
    """Count the expensive operations a gate performs, so a fast path can prove it skipped them.

    A fast path that still enters the machinery it was added to avoid passes
    every verdict comparison and delivers nothing.
    """

    def __init__(self) -> None:
        self.count = 0

    def record(self) -> None:
        self.count += 1

    def assert_at_most(self, limit: int, *, what: str = "expensive operation") -> None:
        limit = require_count(limit, what="limit", minimum=0)
        if self.count > limit:
            raise TooExpensive(
                "%d %s(s) performed against a limit of %d; the fast path entered the "
                "machinery it exists to avoid" % (self.count, what, limit)
            )


def assert_no_loosening(
    cases: Sequence[Any],
    *,
    reference: Callable[[Any], Any],
    candidate: Callable[[Any], Any],
    order: Sequence[Any],
) -> Report:
    """Raise Loosened when the candidate loosened any verdict, either side crashed, or no case was run."""
    report = compare(cases, reference=reference, candidate=candidate, order=order)
    if not report.safe:
        lines = "\n".join(
            "  [%s] %r: %s" % (d.kind, d.case, d.detail)
            for d in report.holes + report.errors
        )
        raise Loosened(
            "%d hole(s) and %d error(s) across %d case(s)%s"
            % (len(report.holes), len(report.errors), report.cases,
               ":\n" + lines if lines else "; with no case compared, nothing is proven"),
            verdict=report.verdict,
            result=report,
        )
    return report
