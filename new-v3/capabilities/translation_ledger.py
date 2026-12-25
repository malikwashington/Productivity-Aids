"""Record every source element's fate, and refuse to emit while any is unresolved.

Capability
    Track what a translator did with each element of its source -- mapped,
    guessed, dropped, or never mapped at all -- and gate emission on there being
    nothing unresolved.

Design problem
    A translator between two representations will always meet elements it cannot
    map.  What it does next decides whether the output can be trusted, and the
    tempting options are both worse than refusing:

      * emit with the gap papered over.  The artifact is runnable, so it passes
        whatever runs it, and the thing that did not translate surfaces as a
        behavioural difference nobody connects back to the translation.
      * emit and report.  The report says four elements were dropped; the
        artifact is already downstream, already imported, already the input to
        something else.  A report that arrives after the artifact is a record,
        not a gate.

    A guess needs its own category, separate from a mapping.  A fuzzy match that
    scored 0.82 against a key is not a translation -- it is a proposal, and
    proposals need a person.  Folding guesses into mappings makes the output look
    complete and makes the score unreviewable, because nothing records what it
    was matched against.

Shape
    Ledger(source_id, tool_version)  -- immutable records accumulate on it
    record(ledger, source, *, target, score, via, reason) -> ledger
    blockers(ledger, *, signed_off=()) -> [str]
    require_emittable(ledger, *, signed_off=()) -> None

    ``signed_off`` names the guesses a person has accepted, by source element, so
    a guess can be cleared without becoming indistinguishable from a mapping.

Deliberately not
    Does not perform the translation.  Does not decide what a sign-off is -- it
    takes the list.  Does not write files.  Does not clear a drop or an unmapped
    element by sign-off: those are gaps in the output, and accepting them is a
    decision to emit something non-equivalent, which belongs outside this.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 5.
    Observed where a renderer dropped an unsupported claim, reported it, and
    rendered anyway.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Optional, Sequence, Tuple

MAPPED = "mapped"
GUESSED = "guessed"
DROPPED = "dropped"
UNMAPPED = "unmapped"


class Fate(NamedTuple):
    source: str
    kind: str
    target: Optional[str] = None
    score: Optional[float] = None
    via: Optional[str] = None
    reason: Optional[str] = None


class Ledger(NamedTuple):
    source_id: str
    tool_version: str
    fates: Tuple[Fate, ...] = ()

    def of_kind(self, kind: str) -> Tuple[Fate, ...]:
        return tuple(fate for fate in self.fates if fate.kind == kind)

    @property
    def total(self) -> int:
        return len(self.fates)

    def describe(self) -> str:
        return "%s via %s: %d element(s) -- %d mapped, %d guessed, %d dropped, %d unmapped" % (
            self.source_id,
            self.tool_version,
            self.total,
            len(self.of_kind(MAPPED)),
            len(self.of_kind(GUESSED)),
            len(self.of_kind(DROPPED)),
            len(self.of_kind(UNMAPPED)),
        )


def new(source_id: str, tool_version: str) -> Ledger:
    """Start a ledger.  Both fields are required and neither is defaulted."""
    if not source_id:
        raise ValueError("a translation ledger must name its source")
    if not tool_version:
        raise ValueError(
            "a translation ledger must name the tool version; the same source "
            "translated by two versions is two different artifacts"
        )
    return Ledger(source_id, tool_version, ())


def record(
    ledger: Ledger,
    source: str,
    *,
    target: Optional[str] = None,
    score: Optional[float] = None,
    via: Optional[str] = None,
    reason: Optional[str] = None,
) -> Ledger:
    """Record one element's fate.  Returns a new ledger.

    The four cases are distinguished by what is supplied:
      target and score  -> guessed (a proposal, needs sign-off)
      target only       -> mapped (an exact correspondence)
      reason only       -> dropped (deliberately not carried, with a reason)
      neither           -> unmapped (met and not handled)
    """
    if not source:
        raise ValueError("an element must be identified")
    if any(fate.source == source for fate in ledger.fates):
        raise ValueError("element %r already has a recorded fate" % source)

    if target is not None and score is not None:
        if not 0.0 <= score <= 1.0:
            raise ValueError("a match score must be between 0 and 1, got %r" % (score,))
        if not via:
            raise ValueError(
                "a guess must record what it matched against; a score with no "
                "matched key cannot be reviewed"
            )
        fate = Fate(source, GUESSED, target=target, score=score, via=via)
    elif target is not None:
        fate = Fate(source, MAPPED, target=target)
    elif reason is not None:
        if not reason.strip():
            raise ValueError("a drop must carry a reason")
        fate = Fate(source, DROPPED, reason=reason)
    else:
        fate = Fate(source, UNMAPPED)

    return ledger._replace(fates=ledger.fates + (fate,))


def blockers(ledger: Ledger, *, signed_off: Iterable[str] = ()) -> Sequence[str]:
    """Everything that makes the output non-equivalent to its source.

    A signed-off guess is cleared.  A drop or an unmapped element is not: those
    are gaps in the output, and clearing them here would let a sign-off list
    authorise emitting something non-equivalent without saying so.
    """
    accepted = frozenset(signed_off)
    found = []

    for fate in ledger.fates:
        if fate.kind == UNMAPPED:
            found.append("unmapped: %s" % fate.source)
        elif fate.kind == DROPPED:
            found.append("dropped: %s (%s)" % (fate.source, fate.reason))
        elif fate.kind == GUESSED and fate.source not in accepted:
            found.append(
                "guessed: %s -> %s (score %.2f via %s; needs sign-off)"
                % (fate.source, fate.target, fate.score, fate.via)
            )

    unknown = sorted(accepted - {f.source for f in ledger.of_kind(GUESSED)})
    for source in unknown:
        found.append(
            "signed off: %s is not a recorded guess; a sign-off for an element with "
            "no proposal clears nothing" % source
        )

    return tuple(found)


def require_emittable(ledger: Ledger, *, signed_off: Iterable[str] = ()) -> None:
    """Raise while anything is unresolved.  This is the gate, before emission."""
    found = blockers(ledger, signed_off=signed_off)
    if found:
        lines = "\n".join("  " + item for item in found)
        raise ValueError(
            "%s\nrefusing to emit: %d unresolved element(s)\n%s"
            % (ledger.describe(), len(found), lines)
        )


def coverage(ledger: Ledger) -> Optional[float]:
    """Exactly-mapped elements over the total, or None when nothing was recorded.

    Guesses are excluded from the numerator deliberately: counting a proposal as
    coverage is the arithmetic that makes a partial translation look complete.
    """
    if ledger.total == 0:
        return None
    return len(ledger.of_kind(MAPPED)) / ledger.total


def as_record(ledger: Ledger) -> Mapping[str, object]:
    """A plain mapping for an evidence artifact.  Every category is present."""
    return {
        "source_id": ledger.source_id,
        "tool_version": ledger.tool_version,
        "total": ledger.total,
        MAPPED: {f.source: f.target for f in ledger.of_kind(MAPPED)},
        GUESSED: {
            f.source: {"target": f.target, "score": f.score, "via": f.via}
            for f in ledger.of_kind(GUESSED)
        },
        DROPPED: {f.source: f.reason for f in ledger.of_kind(DROPPED)},
        UNMAPPED: [f.source for f in ledger.of_kind(UNMAPPED)],
    }
