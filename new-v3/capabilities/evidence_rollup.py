"""Combine weighted evidence into one banded verdict, with contest detection.

Capability
    Roll heterogeneous evidence into a single banded conclusion: agreeing sources
    combine by noisy-OR at their declared weights, a dissenting source above a
    threshold marks the result contested, declared keys are forced to review
    regardless of score, and the review state is derived rather than stored.

Design problem
    Several sources say something about the same subject and they do not agree.
    The usual combinations all lose information that the decision needs:

      * taking the highest-weighted source throws away corroboration.  Three
        weak sources agreeing is stronger than one weak source alone, and
        max() cannot express that.
      * averaging lets a dissenter drag a well-corroborated answer into the
        middle band, where it reads as uncertain rather than disputed.  Those are
        different: uncertain means "we do not know", disputed means "we have two
        answers and one is wrong".
      * summing exceeds one and has to be clamped, and the clamp hides how much
        agreement there was.

    Noisy-OR combines agreement correctly -- each source reduces the remaining
    doubt by its weight -- and leaves dissent to be detected separately rather
    than averaged away.

    The last rule is about state.  A stored "reviewed" flag goes stale the moment
    the evidence changes, and then a subject that has been re-classified still
    reads as reviewed.  Deriving review state from the current score and the
    declared set means it cannot.

Shape
    Evidence(source, value, weight)
    rollup(evidence, *, declared_keys=(), subject_key=None,
           bands=(0.85, 0.50), contest_above=0.50) -> Verdict

    Bands: CONFIDENT above the upper, PROBABLE between, WEAK below.

Deliberately not
    Does not store a review state -- it is derived on every call, so it cannot go
    stale.  Does not classify anything itself: the values are the caller's
    vocabulary.  Does not average.  Does not let agreement outvote a declared key.

Evidence
    Failure class 5 (asserting more than you know).  Observed where a stored
    reviewed flag survived a re-classification, so a changed conclusion still
    read as having been checked.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, NamedTuple, Optional, Sequence, Tuple

CONFIDENT = "confident"
PROBABLE = "probable"
WEAK = "weak"
NONE = "no-evidence"

# Suggested weights: an observed value is worth more than an existing assertion
# nobody has re-checked.
WEIGHT_OBSERVED = 1.0
WEIGHT_DERIVED = 0.7
WEIGHT_ASSERTED = 0.4


class Evidence(NamedTuple):
    source: str
    value: Any
    weight: float


class Verdict(NamedTuple):
    value: Optional[Any]
    score: float
    band: str
    contested_by: Tuple[str, ...]
    needs_review: bool
    reason: str

    @property
    def disputed(self) -> bool:
        """Two answers, one of which is wrong -- distinct from being uncertain."""
        return bool(self.contested_by)


def _noisy_or(weights: Iterable[float]) -> float:
    """Each source reduces the remaining doubt by its weight."""
    doubt = 1.0
    for weight in weights:
        doubt *= 1.0 - weight
    return 1.0 - doubt


def rollup(
    evidence: Sequence[Evidence],
    *,
    declared_keys: Iterable[Any] = (),
    subject_key: Optional[Any] = None,
    bands: Tuple[float, float] = (0.85, 0.50),
    contest_above: float = 0.50,
) -> Verdict:
    """Combine the evidence into one verdict.

    ``declared_keys`` names subjects that must be reviewed whatever the score --
    typically those with a consequence the score cannot express.
    """
    upper, lower = bands
    if not 0 < lower < upper <= 1:
        raise ValueError(
            "bands must satisfy 0 < lower < upper <= 1, got %r" % (bands,)
        )
    for item in evidence:
        if not 0 < item.weight <= 1:
            raise ValueError(
                "source %r declares weight %r; weights must satisfy 0 < weight <= 1"
                % (item.source, item.weight)
            )

    declared = subject_key is not None and subject_key in set(declared_keys)

    if not evidence:
        return Verdict(
            None,
            0.0,
            NONE,
            (),
            True,
            "no evidence was supplied; an absent conclusion needs a person, not a band",
        )

    by_value: Mapping[Any, list] = {}
    for item in evidence:
        by_value.setdefault(item.value, []).append(item)

    scored = sorted(
        ((value, _noisy_or(i.weight for i in items), items) for value, items in by_value.items()),
        key=lambda triple: -triple[1],
    )

    winner, score, supporting = scored[0]
    contested = tuple(
        source
        for value, other_score, items in scored[1:]
        if other_score > contest_above
        for source in sorted(i.source for i in items)
    )

    if score >= upper:
        band = CONFIDENT
    elif score >= lower:
        band = PROBABLE
    else:
        band = WEAK

    needs_review = declared or band != CONFIDENT or bool(contested)

    reasons = [
        "%r supported by %d source(s) at %.2f (%s)"
        % (winner, len(supporting), score, band)
    ]
    if contested:
        reasons.append(
            "contested by %s above the %.2f threshold; this is two answers, not one "
            "uncertain answer" % (", ".join(contested), contest_above)
        )
    if declared:
        reasons.append("the subject is a declared key and is reviewed whatever the score")

    return Verdict(winner, score, band, contested, needs_review, "; ".join(reasons))
