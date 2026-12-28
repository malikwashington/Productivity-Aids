"""Let a claim stand only when a refutation was attempted and failed.

Capability
    Adjudicate a claim by the outcome of an attempt to disprove it, with the
    verdict for "no refutation was attempted" declared up front rather than
    chosen after the fact.

Design problem
    A finding, a claim or an assertion is reviewed, and the review is
    confirmatory: it looks for support and finds some, because a claim worth
    making usually has some.  What distinguishes a claim that holds from one that
    merely sounds right is whether anybody tried to break it and could not.

    Two things then go wrong in practice:

      * the refutation does not run -- the refuter errors, times out, or has no
        evidence to work with -- and the claim quietly inherits the verdict of
        whoever wrote the code that handles the gap.  That verdict is almost
        always "stands", because the claim is already written down and removing
        it feels like a loss.
      * the default is chosen after the outcome is known, which is not a default
        at all.

    So the default must be declared *with the claim*, before the refuter runs,
    and the record must say which verdict came from a refutation and which came
    from the default.

Shape
    Claim(id, statement, default)  -- default is STANDS or FALLS
    adjudicate(claim, *, refute) -> Ruling
    adjudicate_all(claims, *, refute) -> (rulings, summary)

    ``refute`` returns a ``Refutation``: refuted / not-refuted / unable, with a
    reason.  A Ruling records the verdict, its ``basis`` (REFUTED, SURVIVED, or
    DEFAULTED) and the reason, so a defaulted claim can never be read as a tested
    one.

Deliberately not
    Does not pick a default for the caller -- an undeclared default is an error.
    Does not swallow an exception from the refuter into "not refuted": a refuter
    that crashed proved nothing, so it maps to ``unable`` and the declared
    default applies.  Does not rank or score.  Does not re-run a refutation.

Evidence
    Failure class 5 (asserting more than you know) and class 1 (silent success).
    Observed where a verification pass that could not reach its evidence counted
    every claim it could not check as verified.
"""

from __future__ import annotations

from typing import Callable, Iterable, List, NamedTuple, Sequence, Tuple

from ground_rules.errors import InputError
from ground_rules.require import require_sequence_not_str, require_unique_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = ["STANDS", "FALLS", "REFUTED", "SURVIVED", "DEFAULTED", "UNABLE", "NOT_REFUTED", "STATES", "VERDICT_OF",
           "Claim", "Refutation", "Ruling", "Summary", "validate_claim", "refuted", "not_refuted", "unable",
           "adjudicate", "adjudicate_all"]

STANDS = "stands"
FALLS = "falls"

REFUTED = "refuted"
SURVIVED = "survived"
DEFAULTED = "defaulted"

UNABLE = "unable"
NOT_REFUTED = "not-refuted"

# A ruling is either standing or fallen; whether a standing claim was tested is its basis
# (Ruling.judgement reads both).
STATES = (STANDS, FALLS)
VERDICT_OF = {STANDS: PASS, FALLS: FAIL}


class Claim(NamedTuple):
    id: str
    statement: str
    default: str  # STANDS or FALLS, declared before any refutation runs


class Refutation(NamedTuple):
    outcome: str  # REFUTED, NOT_REFUTED or UNABLE
    reason: str


class Ruling(NamedTuple):
    claim_id: str
    verdict: str  # STANDS or FALLS
    basis: str  # REFUTED, SURVIVED or DEFAULTED
    reason: str

    @property
    def tested(self) -> bool:
        """True only when a refutation actually ran and reached a conclusion."""
        return self.basis in (REFUTED, SURVIVED)

    @property
    def judgement(self) -> str:
        """FAIL for a fallen claim; PASS for one that survived a refutation; INCONCLUSIVE for one that
        stands only by its declared default, because nothing tried to break it."""
        if self.verdict == FALLS:
            return FAIL
        return PASS if self.tested else INCONCLUSIVE


class Summary(NamedTuple):
    total: int
    stands: int
    falls: int
    defaulted: int

    @property
    def fully_tested(self) -> bool:
        return self.total > 0 and self.defaulted == 0

    @property
    def judgement(self) -> str:
        """FAIL when any claim fell, INCONCLUSIVE when none was judged or any went untested."""
        if self.falls:
            return FAIL
        return PASS if self.fully_tested else INCONCLUSIVE


def validate_claim(claim: Claim) -> None:
    """Raise InputError unless the claim declares a usable default."""
    if not isinstance(claim, Claim):
        raise InputError("a claim must be a Claim, not %.60r" % (claim,))
    if claim.default not in (STANDS, FALLS):
        raise InputError(
            "claim %r must declare its default as %r or %r before any refutation "
            "runs, got %r -- a default chosen after the outcome is not a default"
            % (claim.id, STANDS, FALLS, claim.default)
        )
    if not isinstance(claim.id, str) or not claim.id:
        raise InputError("a claim must carry an id")


def refuted(reason: str) -> Refutation:
    return Refutation(REFUTED, reason)


def not_refuted(reason: str) -> Refutation:
    return Refutation(NOT_REFUTED, reason)


def unable(reason: str) -> Refutation:
    return Refutation(UNABLE, reason)


def adjudicate(claim: Claim, *, refute: Callable[[Claim], Refutation]) -> Ruling:
    """Rule on one claim.

    A refuter that raises is treated as ``unable``: a crash disproves nothing, so
    the declared default applies and the basis records that it was never tested.
    """
    validate_claim(claim)
    if not callable(refute):
        raise InputError("refute must be a callable, not %s" % type(refute).__name__)

    try:
        attempt = refute(claim)
    except Exception as exc:  # noqa: BLE001 -- a crashed refuter proved nothing
        attempt = unable("the refuter raised %s: %s" % (type(exc).__name__, exc))

    if not isinstance(attempt, Refutation):
        attempt = unable("the refuter returned %r, which is not a refutation" % (attempt,))

    if attempt.outcome == REFUTED:
        return Ruling(claim.id, FALLS, REFUTED, attempt.reason)
    if attempt.outcome == NOT_REFUTED:
        return Ruling(claim.id, STANDS, SURVIVED, attempt.reason)
    return Ruling(
        claim.id,
        claim.default,
        DEFAULTED,
        "no refutation was possible (%s); the declared default %r applies"
        % (attempt.reason, claim.default),
    )


def adjudicate_all(
    claims: Iterable[Claim], *, refute: Callable[[Claim], Refutation]
) -> Tuple[Sequence[Ruling], Summary]:
    """Rule on every claim and summarise, counting the untested ones separately."""
    listed = require_unique_names(require_sequence_not_str(claims, what="claims"), what="claim ids",
                                  name_of=lambda claim: claim.id)
    for claim in listed:
        validate_claim(claim)
    rulings: List[Ruling] = [adjudicate(claim, refute=refute) for claim in listed]
    return (
        tuple(rulings),
        Summary(
            total=len(rulings),
            stands=sum(1 for r in rulings if r.verdict == STANDS),
            falls=sum(1 for r in rulings if r.verdict == FALLS),
            defaulted=sum(1 for r in rulings if r.basis == DEFAULTED),
        ),
    )
