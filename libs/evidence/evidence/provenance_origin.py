"""Capability: a default that cannot impersonate a claim, and an absent authority that is not the
highest one.

Design problem:
    A field arrives from several places -- a caller supplied it, an upstream system asserted it, a
    lookup resolved it, or nothing did and a default filled in. Downstream, all four look identical: a
    value. Two failures follow, and both read as correct.

    - **A default impersonates a claim.** The code sets `classification = "public"` when nothing
      classified the record, and a consumer reads that as "someone determined this is public". A
      report then counts it among the classified population. The fix is not a better default -- it is
      that a default must be *distinguishable* from an assertion, so a consumer can decline to act on
      one.
    - **Absent authority is treated as the highest authority.** The inverse, and worse. A missing
      approval level, trust tier or sensitivity reads as unrestricted, because the absent value sorts
      first, or is falsy, or was initialised to the permissive end. "No restriction recorded" becomes
      "no restriction", and a record nobody assessed is handled as one assessed to be safe.

    The mechanism is small: carry the origin beside the value, order the origins by authority, and make
    *absent* the lowest rather than a blank that sorts anywhere. Then resolving between several sources
    is a declared precedence rather than whichever assignment happened last, and a consumer that needs a
    real claim can require one.

    The second rule that matters: when two sources at the *same* authority disagree, that is a conflict
    and not a tie to be broken by order. Picking one silently is how two owners of one fact persist for
    years -- each writing its own value, each correct from where it sits, and the output depending on
    load order.

Shape:
    ABSENT < DEFAULT < INFERRED < DECLARED < ATTESTED
    Sourced(value, origin, by)
      .is_claim / .at_least(origin)
    Conflict                                      -- carries .origin and .values
    resolve(candidates, *, require=None) -> Sourced
    most_authoritative(candidates) -> Sourced

Deliberately not:
    - It does not supply defaults. It makes a default declarable as one; what the default is remains the
      caller's.
    - It does not validate the value. Whether "public" is a legal classification is a schema question.
    - It does not merge values at the same authority. That is the conflict, and resolving it silently is
      the failure.
    - It does not persist the origin. Storing it alongside the value is a schema change the caller owns;
      what this gives is the vocabulary and the precedence.

Evidence:
    Failure class 5 (asserting more than you know). Drawn from a survey listing, as separate findings in
    one system, "a default that impersonates a real claim" and "absent authority treated as highest
    authority" -- alongside "two owners of one fact, with the drift already present".
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, NamedTuple, Optional, Sequence

from ground_rules import canonical
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_sequence_not_str

__all__ = [
    "ABSENT",
    "DEFAULT",
    "INFERRED",
    "DECLARED",
    "ATTESTED",
    "ORIGINS",
    "Sourced",
    "Conflict",
    "BelowRequired",
    "resolve",
    "most_authoritative",
]

#: Nothing provided a value. The lowest authority, and never the permissive end of a scale.
ABSENT = "absent"
#: A fallback the code chose because nothing else did. Not a claim about the world.
DEFAULT = "default"
#: Derived by a rule or a heuristic. A claim, with a stated method and no human behind it.
INFERRED = "inferred"
#: Stated by a caller or an operator. A claim with a person behind it.
DECLARED = "declared"
#: Stated by an authoritative upstream system of record. The highest.
ATTESTED = "attested"

#: Ordered least to most authoritative. ABSENT is first so that "nothing recorded" can never win a
#: comparison against something that was.
ORIGINS: Sequence[str] = (ABSENT, DEFAULT, INFERRED, DECLARED, ATTESTED)

_RANK: Dict[str, int] = {origin: index for index, origin in enumerate(ORIGINS)}

#: Origins that constitute a claim about the world. A consumer that must not act on a fallback requires
#: one of these.
_CLAIMS = frozenset({INFERRED, DECLARED, ATTESTED})

# The origin names are ranks of authority, not verdict states.
STATES = ()


class BelowRequired(Unsatisfied):
    """The best available value is below the authority the caller required. `.result` is that Sourced."""


class Conflict(InputError):
    """Two sources of equal authority disagree.

    Raised rather than resolved by order. Silently picking one is how two owners of one fact persist --
    each correct from where it sits, with the output depending on which loaded last.
    """

    def __init__(self, origin: str, values: Sequence[Any], by: Sequence[str]) -> None:
        self.origin = origin
        self.values = list(values)
        self.by = list(by)
        super().__init__(
            f"{len(self.values)} sources at authority {origin!r} disagree "
            f"({', '.join(sorted(str(name) for name in by))}); this is a conflict, not a tie to break by order"
        )


class Sourced(NamedTuple):
    """A value and where its authority comes from.

    `by` names the specific source -- a system, a file, a person -- which is what makes a conflict
    actionable: "two attested sources disagree" is unhelpful, "the registry and the catalog disagree" is
    a conversation.
    """

    value: Any
    origin: str
    by: str = ""

    @property
    def is_claim(self) -> bool:
        """Whether this is an assertion about the world rather than a fallback or an absence."""
        return isinstance(self.origin, str) and self.origin in _CLAIMS

    def at_least(self, origin: str) -> bool:
        """Whether this value's authority meets or exceeds `origin`."""
        _check(self.origin)
        _check(origin)
        return _RANK[self.origin] >= _RANK[origin]

    def describe(self) -> str:
        source = f" by {self.by}" if self.by else ""
        return f"{self.value!r} ({self.origin}{source})"


def most_authoritative(candidates: Iterable[Sourced]) -> Sourced:
    """The highest-authority candidate, raising Conflict when the top two disagree at equal authority.

    An empty input returns a Sourced at ABSENT rather than raising: "nothing provided a value" is a real
    answer and the caller may legitimately be fine with it -- what it must not do is read as a claim,
    which `is_claim` prevents.
    """
    pool = list(require_sequence_not_str(candidates, what="candidates"))
    for candidate in pool:
        if not isinstance(candidate, Sourced):
            raise InputError(f"candidates must be Sourced values, not {candidate!r:.60}")
        _check(candidate.origin)
    if not pool:
        return Sourced(value=None, origin=ABSENT, by="")

    top = max(_RANK[candidate.origin] for candidate in pool)
    at_top = [candidate for candidate in pool if _RANK[candidate.origin] == top]
    # Canonical bytes: equal means the same value and type, so 1, 1.0 and True disagree.
    distinct = {canonical.encode(candidate.value) for candidate in at_top}
    if len(distinct) > 1:
        raise Conflict(
            at_top[0].origin,
            [candidate.value for candidate in at_top],
            [candidate.by for candidate in at_top],
        )
    return at_top[0]


def resolve(candidates: Iterable[Sourced], *, require: Optional[str] = None) -> Sourced:
    """The winning value, optionally requiring a minimum authority.

    `require` is how a consumer declines to act on a fallback: `resolve(..., require=DECLARED)` raises
    unless something actually declared the value. Without it, a DEFAULT or an ABSENT can win -- which is
    correct when the caller genuinely wants whatever is available, and is the failure when it does not.

    Raises BelowRequired (an Unsatisfied) when the winner is below `require`, naming what was available so
    the caller can see whether the gap is a missing source or a misconfigured one.
    """
    winner = most_authoritative(candidates)
    if require is not None:
        _check(require)
        if not winner.at_least(require):
            raise BelowRequired(
                f"the best available value is {winner.describe()}, below the required authority "
                f"{require!r}; a fallback must not be read as a claim",
                result=winner,
            )
    return winner


def _check(origin: str) -> None:
    if not isinstance(origin, str) or origin not in _RANK:
        raise InputError(
            f"unknown origin {origin!r}; expected one of {', '.join(ORIGINS)}"
        )
