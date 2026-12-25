"""Preconditions as data: verified before the check and recorded in its evidence.

Capability
    Declare each state a check assumes, verify it, optionally establish the ones
    that do not hold, and record which happened -- with ``unknown`` as a first
    class outcome rather than a silent pass.

Design problem
    When a check's setup is larger than the check, the evidence describes the
    check and hides the state it assumed.  The record says "the comparison
    passed" and does not say that the comparison ran against a fixture created
    moments earlier, or against one left behind by a run three weeks ago, or that
    nobody knows which.

    Four things have to be in the record and usually are not:

      * whether the precondition was **verified** or merely hoped for.  A
        precondition with no verifier is not satisfied; it is unknown, and
        letting it default to satisfied is how a suite comes to depend on state
        nobody can name.
      * whether it was **reused or created**.  A reused fixture carries whatever
        a previous run did to it.
      * who **owns** it, because the one that fails will need a person.
      * whether establishing it is **reversible**, because an irreversible
        establish accumulates, and the accumulation is invisible until a quota
        is reached.

    A broken verifier is also unknown, not false.  A verifier that raised did not
    observe the world, and treating its exception as "the precondition does not
    hold" invites an establish step that was never needed.

Shape
    Precondition(name, verify, owner, establish, reversal)
    establish_all(preconditions, *, allow_establish=True) -> [Entry]
    gate(entries) -> verdict

    Verdicts: READY, BLOCKED, INCONCLUSIVE.  An empty precondition list is
    INCONCLUSIVE, never READY -- nothing was checked.

Deliberately not
    Does not establish anything unless told to.  Does not clean up -- reversal is
    recorded and left to the caller, because reversing on the way out of a failed
    check destroys the state somebody needs to look at.  Does not decide that
    inconclusive means failure; that is the caller's policy.  Does not sample a
    clock.

Evidence
    Failure class 5 (asserting more than you know) and class 1.  Observed where a
    zero-step workflow reported success, and where a check's evidence recorded
    the comparison and nothing about the fixture it compared.
"""

from __future__ import annotations

from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

HELD = "held"
NOT_HELD = "not-held"
UNKNOWN = "unknown"

READY = "ready"
BLOCKED = "blocked"
INCONCLUSIVE = "inconclusive"


class Precondition(NamedTuple):
    name: str  # a stable id, never prose
    verify: Optional[Callable[[], bool]] = None  # None -> cannot be checked -> UNKNOWN
    owner: str = "unspecified"
    establish: Optional[Callable[[], str]] = None  # returns the identity it created
    reversal: Optional[Callable[[], None]] = None  # None -> this one accumulates


class Entry(NamedTuple):
    name: str
    state: str
    owner: str
    identity: str = ""
    detail: str = ""
    established: bool = False
    reversible: bool = False

    @property
    def reused(self) -> bool:
        """True when the precondition held without this run creating it."""
        return self.state == HELD and not self.established


def establish_all(
    preconditions: Sequence[Precondition], *, allow_establish: bool = True
) -> List[Entry]:
    """Verify each precondition and record what happened to it.

    A verifier that raises yields UNKNOWN, not NOT_HELD: a verifier that crashed
    did not observe the world, and reading its exception as "does not hold"
    invites an establish step that was never needed.
    """
    entries: List[Entry] = []

    for precondition in preconditions:
        if not precondition.name:
            raise ValueError("every precondition needs a stable name")

        state = UNKNOWN
        detail = ""
        identity = ""
        established = False

        if precondition.verify is None:
            detail = (
                "no verifier declared; a precondition that cannot be checked is "
                "unknown, not satisfied"
            )
        else:
            try:
                state = HELD if precondition.verify() else NOT_HELD
            except Exception as exc:  # noqa: BLE001 -- a crashed verifier observed nothing
                state = UNKNOWN
                detail = "verifier raised %s: %s" % (type(exc).__name__, exc)

            if state == NOT_HELD and allow_establish and precondition.establish is not None:
                try:
                    identity = precondition.establish()
                    established = True
                    # Re-verify: an establish step that reports success and leaves
                    # the precondition unmet is the failure worth catching.
                    state = HELD if precondition.verify() else NOT_HELD
                    if state == NOT_HELD:
                        detail = "establish ran and the precondition still does not hold"
                except Exception as exc:  # noqa: BLE001
                    state = UNKNOWN
                    detail = "establish raised %s: %s" % (type(exc).__name__, exc)

        entries.append(
            Entry(
                name=precondition.name,
                state=state,
                owner=precondition.owner,
                identity=identity or "",
                detail=detail,
                established=established,
                reversible=precondition.reversal is not None,
            )
        )

    return entries


def gate(entries: Sequence[Entry]) -> Tuple[str, str]:
    """Reduce the ledger to a verdict and a reason.

    An empty ledger is INCONCLUSIVE: nothing was checked, and a check with no
    verified preconditions has not established that it ran against anything.
    """
    if not entries:
        return INCONCLUSIVE, (
            "no preconditions were declared; nothing was checked, so nothing is known "
            "about the state this ran against"
        )

    not_held = [e for e in entries if e.state == NOT_HELD]
    if not_held:
        return BLOCKED, "%d precondition(s) do not hold: %s" % (
            len(not_held),
            ", ".join("%s (owner %s)" % (e.name, e.owner) for e in not_held),
        )

    unknown = [e for e in entries if e.state == UNKNOWN]
    if unknown:
        return INCONCLUSIVE, "%d precondition(s) could not be verified: %s" % (
            len(unknown),
            ", ".join("%s (%s)" % (e.name, e.detail or "no detail") for e in unknown),
        )

    created = [e for e in entries if e.established]
    reused = [e for e in entries if e.reused]
    irreversible = [e for e in entries if e.established and not e.reversible]

    reason = "%d precondition(s) held: %d reused, %d created by this run" % (
        len(entries),
        len(reused),
        len(created),
    )
    if irreversible:
        reason += "; %d created without a reversal, which accumulates: %s" % (
            len(irreversible),
            ", ".join(e.name for e in irreversible),
        )
    return READY, reason


def require_ready(entries: Sequence[Entry]) -> Tuple[str, str]:
    """Raise unless every declared precondition was verified to hold."""
    verdict, reason = gate(entries)
    if verdict != READY:
        raise ValueError("%s: %s" % (verdict, reason))
    return verdict, reason
