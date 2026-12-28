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

    Bands: CONFIDENT above the upper, PROBABLE between, WEAK below.  A Verdict's
    ``.verdict`` is PASS only when nothing needs review: a probable, weak, absent,
    contested or declared result is INCONCLUSIVE, so a score never reads as a pass
    on its own.

    One source repeating a value is one source: the evidence is collapsed to the
    heaviest weight per (source, value) before the noisy-OR, so ten copies of one
    reading do not corroborate themselves (b1 D19).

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

from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ground_rules import canonical
from ground_rules.errors import InputError
from ground_rules.require import require_finite, require_sequence_not_str
from ground_rules.verdict import INCONCLUSIVE, PASS

__all__ = ["CONFIDENT", "PROBABLE", "WEAK", "NONE", "WEIGHT_OBSERVED", "WEIGHT_DERIVED", "WEIGHT_ASSERTED",
           "VERDICT_OF", "Evidence", "Verdict", "rollup"]

CONFIDENT = "confident"
PROBABLE = "probable"
WEAK = "weak"
NONE = "no-evidence"

# A band alone never passes: only a confident, uncontested, undeclared result does (Verdict.verdict).
VERDICT_OF = {CONFIDENT: PASS, PROBABLE: INCONCLUSIVE, WEAK: INCONCLUSIVE, NONE: INCONCLUSIVE}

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

    @property
    def verdict(self) -> str:
        """PASS only when the result needs no review; everything else is INCONCLUSIVE."""
        return INCONCLUSIVE if self.needs_review else VERDICT_OF[self.band]


def _noisy_or(weights: Iterable[float]) -> float:
    """Each source reduces the remaining doubt by its weight."""
    doubt = 1.0
    for weight in weights:
        doubt *= 1.0 - weight
    return 1.0 - doubt


def _item(item: Any) -> Evidence:
    if isinstance(item, Evidence):
        found = item
    elif isinstance(item, (tuple, list)) and len(item) == 3:
        found = Evidence(*item)
    else:
        raise InputError("evidence must hold Evidence(source, value, weight), not %.60r" % (item,))
    if not isinstance(found.source, str) or not found.source:
        raise InputError("evidence source must be a non-empty str, not %.60r" % (found.source,))
    weight = require_finite(found.weight, what="the weight of source %r" % found.source)
    if not 0 <= weight <= 1:
        raise InputError(
            "source %r declares weight %r; weights must satisfy 0 <= weight <= 1" % (found.source, found.weight)
        )
    return Evidence(found.source, found.value, weight)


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
    pair = require_sequence_not_str(bands, what="bands")
    if len(pair) != 2:
        raise InputError("bands must be (upper, lower), got %r" % (bands,))
    upper = require_finite(pair[0], what="the upper band")
    lower = require_finite(pair[1], what="the lower band")
    if not 0 < lower < upper <= 1:
        raise InputError("bands must satisfy 0 < lower < upper <= 1, got %r" % (bands,))
    contest = require_finite(contest_above, what="contest_above")
    declared_set = {canonical.encode(key) for key in require_sequence_not_str(declared_keys, what="declared_keys")}
    items = [_item(item) for item in require_sequence_not_str(evidence, what="evidence")]

    declared = subject_key is not None and canonical.encode(subject_key) in declared_set

    if not items:
        return Verdict(
            None,
            0.0,
            NONE,
            (),
            True,
            "no evidence was supplied; an absent conclusion needs a person, not a band",
        )

    # One weight per (source, value): the heaviest. A source repeating itself adds nothing.
    heaviest: Dict[Tuple[str, bytes], Evidence] = {}
    for item in items:
        # Canonical bytes, so 1, 1.0 and True stay different values.
        key = (item.source, canonical.encode(item.value))
        if key not in heaviest or item.weight > heaviest[key].weight:
            heaviest[key] = item
    by_value: Dict[bytes, List[Evidence]] = {}
    for (source, identity), item in heaviest.items():
        by_value.setdefault(identity, []).append(item)

    scored = sorted(
        ((group[0].value, _noisy_or(i.weight for i in group), group) for group in by_value.values()),
        key=lambda triple: -triple[1],
    )

    winner, score, supporting = scored[0]
    contested = tuple(
        source
        for value, other_score, group in scored[1:]
        if other_score > contest
        for source in sorted(i.source for i in group)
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
            "uncertain answer" % (", ".join(contested), contest)
        )
    if declared:
        reasons.append("the subject is a declared key and is reviewed whatever the score")

    return Verdict(winner, score, band, contested, needs_review, "; ".join(reasons))
