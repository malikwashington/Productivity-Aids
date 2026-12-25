"""Refuse to act when the population shrank too much, and call an empty one blind.

Capability
    Compare a live population against the last known one and decide whether a
    reconciliation may act: a large vanished share refuses outright, a moderate
    one demands per-key absence proof, and an empty live population is reported
    as blind rather than as everything having vanished.

Design problem
    A reconciliation compares what is there against what was there and acts on
    the difference.  When the *read* is what changed rather than the world, the
    difference is enormous and entirely wrong -- and the action is usually
    destructive.

    An empty live population is the extreme case and the most dangerous, because
    it is also the cleanest-looking: every previously-known key is now absent,
    the diff is total, and nothing about the shape of the result says "the source
    did not answer".  That has to be its own state.  "Everything vanished" and
    "we did not manage to look" are the same observation and opposite
    conclusions.

    Below that, a threshold is not enough on its own, because any single
    threshold is either so low it blocks legitimate large changes or so high it
    permits a bad read.  Two thresholds and a middle band work: refuse above the
    upper one, and in the band between them demand that each key's absence be
    proven individually -- which converts a cheap bulk inference into an
    expensive specific one at exactly the point where the cost is justified.

Shape
    assess(live_count, known_count, *, refuse_above=0.5,
           prove_above=0.1) -> Assessment

    States: PROCEED, PROVE_EACH, REFUSE, BLIND.

Deliberately not
    Does not read a population or act on one.  Does not treat an empty live
    population as a complete vanishing.  Does not prove anything itself -- the
    per-key proof is a different capability, and this says when it is required.
    Does not pick thresholds for the caller.

Evidence
    Failure class 1 (silent wrong result) and class 4.  Observed where an empty
    read produced a total diff and the removal was carried out.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

PROCEED = "proceed"
PROVE_EACH = "prove-each"
REFUSE = "refuse"
BLIND = "blind"


class Assessment(NamedTuple):
    state: str
    vanished: int
    vanished_share: Optional[float]
    reason: str

    @property
    def may_act(self) -> bool:
        return self.state == PROCEED

    @property
    def needs_per_key_proof(self) -> bool:
        return self.state == PROVE_EACH


def assess(
    live_count: int,
    known_count: int,
    *,
    refuse_above: float = 0.5,
    prove_above: float = 0.1,
) -> Assessment:
    """Decide whether a reconciliation may act on the observed shrinkage."""
    if live_count < 0 or known_count < 0:
        raise ValueError("counts must not be negative")
    if not 0 < prove_above < refuse_above <= 1:
        raise ValueError(
            "thresholds must satisfy 0 < prove_above < refuse_above <= 1, got "
            "prove_above=%r refuse_above=%r" % (prove_above, refuse_above)
        )

    if known_count == 0:
        return Assessment(
            PROCEED,
            0,
            None,
            "nothing was known previously, so there is no shrinkage to judge",
        )

    if live_count == 0:
        return Assessment(
            BLIND,
            known_count,
            1.0,
            "the live population is empty against %d previously known; 'everything "
            "vanished' and 'the source did not answer' are the same observation and "
            "opposite conclusions, so this is blind rather than clean" % known_count,
        )

    vanished = max(0, known_count - live_count)
    share = vanished / known_count

    if share > refuse_above:
        return Assessment(
            REFUSE,
            vanished,
            share,
            "%d of %d (%.1f%%) are missing, above the %.0f%% refusal threshold; a read "
            "that changed this much is more likely than a world that did"
            % (vanished, known_count, share * 100, refuse_above * 100),
        )

    if share > prove_above:
        return Assessment(
            PROVE_EACH,
            vanished,
            share,
            "%d of %d (%.1f%%) are missing, above the %.0f%% bulk-inference threshold; "
            "each absence must be proven individually before it is acted on"
            % (vanished, known_count, share * 100, prove_above * 100),
        )

    return Assessment(
        PROCEED,
        vanished,
        share,
        "%d of %d (%.1f%%) are missing, within the bulk-inference threshold"
        % (vanished, known_count, share * 100),
    )


def require_actionable(
    live_count: int,
    known_count: int,
    *,
    refuse_above: float = 0.5,
    prove_above: float = 0.1,
) -> Assessment:
    """Raise unless the shrinkage is small enough to act on without per-key proof."""
    assessment = assess(
        live_count, known_count, refuse_above=refuse_above, prove_above=prove_above
    )
    if not assessment.may_act:
        raise ValueError("%s: %s" % (assessment.state, assessment.reason))
    return assessment
