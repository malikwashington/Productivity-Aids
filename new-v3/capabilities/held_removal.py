"""Hold a removal until the same conclusion has been reached repeatedly and completely.

Capability
    A hold / release / clear state machine for destructive decisions: a removal is
    held on first sight, released only after the same set has been seen a declared
    number of consecutive times from a complete read of every named source, and
    the chain resets on any disagreement.

Design problem
    A reconciliation decides something should be deleted.  Acting on the first
    observation is wrong, because the first observation is the one most likely to
    be an artifact of the read: a source that was slow, a page that was missed, a
    filter that was wrong this once.  The deletion is irreversible and the
    mistake is not.

    Waiting is not enough on its own.  Three specific properties decide whether
    the hold actually protects anything:

      * the decision must be about a *set*, identified by digest.  Counting "three
        consecutive confirmations" while the set changes underneath means three
        different decisions were each confirmed once.
      * the read must have been complete.  A confirmation drawn from a partial
        read is the original error, repeated with more confidence.
      * a flap resets the chain.  If the thing reappears once and vanishes again,
        the count starting from where it left off treats an unstable observation
        as a stable one.

Shape
    Hold(subject, decision, set_digest, first_seen, consecutive)
    observe(hold, *, decision, set_digest, complete, sources_read,
            named_sources, now) -> (hold, action)

    Actions: HOLD, RELEASE, CLEARED.  ``decision`` is a typed token, not prose.

Deliberately not
    Does not delete.  Does not sample a clock -- ``now`` is supplied.  Does not
    release on an incomplete read, however many times the conclusion repeats.
    Does not carry a count across a changed set digest.

Evidence
    Failure class 4 (destroying human work) and class 1.  Observed where a
    removal acted on a single reconciliation pass whose source read had silently
    truncated.
"""

from __future__ import annotations

from typing import Iterable, NamedTuple, Optional, Tuple

HOLD = "hold"
RELEASE = "release"
CLEARED = "cleared"


class Hold(NamedTuple):
    subject: str
    decision: str
    set_digest: str
    first_seen: float
    consecutive: int

    @property
    def age_at(self) -> float:
        return self.first_seen


class Decision(NamedTuple):
    action: str
    hold: Optional[Hold]
    reason: str

    @property
    def may_act(self) -> bool:
        return self.action == RELEASE


def observe(
    hold: Optional[Hold],
    *,
    subject: str,
    decision: Optional[str],
    set_digest: str,
    complete: bool,
    sources_read: Iterable[str],
    named_sources: Iterable[str],
    now: float,
    required_consecutive: int = 3,
    minimum_hold_seconds: float = 0.0,
) -> Decision:
    """Fold one observation into the hold state.

    ``decision=None`` means this pass reached no destructive conclusion, which
    clears any hold: the thing is back, and the chain must not resume later from
    where it stopped.
    """
    if required_consecutive < 2:
        raise ValueError(
            "a hold that releases on fewer than two sightings is not a hold; the "
            "first observation is the one most likely to be a read artifact"
        )

    if decision is None:
        return Decision(
            CLEARED,
            None,
            "no destructive conclusion this pass; the chain is reset rather than "
            "resumed, because a flap is an unstable observation",
        )

    missing = sorted(set(named_sources) - set(sources_read))
    if not complete or missing:
        detail = "the read was incomplete"
        if missing:
            detail += " (never reached %s)" % ", ".join(missing)
        return Decision(
            HOLD,
            hold,
            "%s; a confirmation drawn from a partial read is the original error "
            "repeated with more confidence" % detail,
        )

    if (
        hold is None
        or hold.subject != subject
        or hold.decision != decision
        or hold.set_digest != set_digest
    ):
        fresh = Hold(subject, decision, set_digest, now, 1)
        if hold is None:
            why = "first sighting"
        elif hold.set_digest != set_digest:
            why = (
                "the set changed (%s -> %s), so the previous count confirmed a "
                "different decision" % (hold.set_digest, set_digest)
            )
        else:
            why = "the decision changed from %r to %r" % (hold.decision, decision)
        return Decision(HOLD, fresh, "%s; holding at 1 of %d" % (why, required_consecutive))

    advanced = hold._replace(consecutive=hold.consecutive + 1)

    if advanced.consecutive < required_consecutive:
        return Decision(
            HOLD,
            advanced,
            "confirmed %d of %d consecutive complete reads"
            % (advanced.consecutive, required_consecutive),
        )

    held_for = now - advanced.first_seen
    if held_for < minimum_hold_seconds:
        return Decision(
            HOLD,
            advanced,
            "confirmed %d time(s) but held only %.0fs of the required %.0fs"
            % (advanced.consecutive, held_for, minimum_hold_seconds),
        )

    return Decision(
        RELEASE,
        advanced,
        "the same decision over the same set (%s) confirmed %d consecutive times "
        "from complete reads, held %.0fs"
        % (set_digest, advanced.consecutive, held_for),
    )


def describe(hold: Optional[Hold], required_consecutive: int = 3) -> str:
    """A line fit for an operational surface."""
    if hold is None:
        return "no hold"
    return "%s: %s over %s, %d of %d confirmations" % (
        hold.subject,
        hold.decision,
        hold.set_digest,
        hold.consecutive,
        required_consecutive,
    )
