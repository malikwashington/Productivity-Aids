"""Believe an outcome only when independent witnesses of different kinds agree.

Capability
    Combine witnesses of distinct kinds -- a self-reported status, a process exit
    code, an artifact that names its own subject -- and refuse to believe a
    success until enough of them, of enough different kinds, agree about the same
    subject.

Design problem
    Each witness to "did this work" fails in a way the others do not:

      * a self-reported status is written by the thing being judged, so a crash
        between the work and the write leaves the last good status standing;
      * an exit code is produced by the runner, not the work, so a crash becomes
        a non-zero code that is indistinguishable from a legitimate failure, and
        a wrapper that swallows it becomes a zero;
      * an artifact can be stale.  It proves something ran, not that *this* run
        ran -- unless it names its subject, and the subject is checked.

    Combining them does not help unless two further rules hold.  The witnesses
    must be of *different kinds*: three readings of the same status file are one
    witness, and counting them as three is the most common way a quorum is faked.
    And they must agree about the same **subject** -- a digest, a version, an id.
    Two witnesses agreeing that "something succeeded" while naming different
    subjects is the stale-artifact failure wearing a quorum's clothes.

Shape
    Witness(kind, subject, outcome, detail)
    settle(witnesses, *, subject, required_kinds) -> Settlement

    Outcomes: SUCCESS, FAILURE, UNKNOWN.  A Settlement is SETTLED only when every
    required kind is present, every present witness names ``subject``, and none
    of them says FAILURE or UNKNOWN.  Anything else is DISPUTED or UNWITNESSED,
    with the reason naming what was missing.

Deliberately not
    Does not weight or vote -- one FAILURE outranks any number of successes,
    because a quorum that can outvote a failure is a quorum that hides one.  Does
    not accept two witnesses of the same kind as two witnesses.  Does not infer a
    subject.  Does not read anything: each witness is gathered by its own caller,
    which is what keeps them independent.

Evidence
    Failure class 6 (trusting a channel that does not carry the guarantee) and
    class 3.  Observed where a report keyed by request number let a previous
    run's artifact satisfy a later gate, so a crashed run passed on the strength
    of its predecessor's output.
"""

from __future__ import annotations

from typing import Iterable, NamedTuple, Sequence, Tuple

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_finite, require_names, require_sequence_not_str
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = ["SUCCESS", "FAILURE", "UNKNOWN", "SETTLED", "DISPUTED", "UNWITNESSED", "SELF_REPORTED", "EXIT_CODE",
           "ARTIFACT", "DEFAULT_REQUIRED_KINDS", "STATES", "VERDICT_OF", "Witness", "Settlement", "NotSettled",
           "exit_code_witness", "settle", "require_settled"]

SUCCESS = "success"
FAILURE = "failure"
UNKNOWN = "unknown"

SETTLED = "settled"
DISPUTED = "disputed"
UNWITNESSED = "unwitnessed"

# The three kinds that fail independently.  A caller may use its own names; these
# are supplied because they are the set that has to be covered.
SELF_REPORTED = "self-reported"
EXIT_CODE = "exit-code"
ARTIFACT = "artifact"

DEFAULT_REQUIRED_KINDS: Tuple[str, ...] = (SELF_REPORTED, EXIT_CODE, ARTIFACT)

# The settlement statuses are the states; outcomes and kinds are witness vocabulary.
STATES = (SETTLED, DISPUTED, UNWITNESSED)
VERDICT_OF = {SETTLED: PASS, DISPUTED: FAIL, UNWITNESSED: INCONCLUSIVE}


class NotSettled(Unsatisfied):
    """The witnesses do not settle the subject. `.result` is the Settlement."""


class Witness(NamedTuple):
    kind: str
    subject: str
    outcome: str
    detail: str = ""


class Settlement(NamedTuple):
    status: str
    subject: str
    kinds_present: Tuple[str, ...]
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == SETTLED

    @property
    def verdict(self) -> str:
        return VERDICT_OF[self.status]


def exit_code_witness(code: int, *, subject: str) -> Witness:
    """Turn a process exit code into a witness, keeping a crash distinguishable.

    A negative code on POSIX means the process was signalled, which is not a
    verdict about the work -- it is the absence of one.
    """
    number = require_finite(code, what="exit code")
    if number != int(number):
        raise InputError("an exit code is a whole number, not %r" % (code,))
    code = int(number)
    if not isinstance(subject, str):
        raise InputError("subject must be a str, not %s" % type(subject).__name__)
    if code == 0:
        return Witness(EXIT_CODE, subject, SUCCESS, "exit 0")
    if code < 0:
        return Witness(
            EXIT_CODE,
            subject,
            UNKNOWN,
            "the process was signalled (%d); that is the absence of a verdict, not a failure"
            % code,
        )
    return Witness(EXIT_CODE, subject, FAILURE, "exit %d" % code)


def settle(
    witnesses: Iterable[Witness],
    *,
    subject: str,
    required_kinds: Sequence[str] = DEFAULT_REQUIRED_KINDS,
) -> Settlement:
    """Settle an outcome against a named subject.

    Every required kind must be present exactly in kind -- duplicates of one kind
    do not stand in for a missing one.
    """
    if not isinstance(subject, str) or not subject:
        raise InputError(
            "a settlement needs a subject; witnesses agreeing that 'something "
            "succeeded' is the stale-artifact failure wearing a quorum's clothes"
        )
    required_kinds = require_names(required_kinds, what="required_kinds")

    collected = require_sequence_not_str(witnesses, what="witnesses")
    for witness in collected:
        if not isinstance(witness, Witness) or not isinstance(witness.kind, str):
            raise InputError("witnesses must hold Witness records with a str kind, not %.60r" % (witness,))
    kinds_present = tuple(sorted({w.kind for w in collected}))

    wrong_subject = [w for w in collected if w.subject != subject]
    if wrong_subject:
        names = ", ".join("%s names %r" % (w.kind, w.subject) for w in wrong_subject)
        return Settlement(
            DISPUTED,
            subject,
            kinds_present,
            "witnesses name a different subject (%s); agreement about a different "
            "thing is not agreement about this one" % names,
        )

    failures = [w for w in collected if w.outcome == FAILURE]
    if failures:
        return Settlement(
            DISPUTED,
            subject,
            kinds_present,
            "%s reports failure (%s); one failure outranks any number of successes"
            % (failures[0].kind, failures[0].detail or "no detail"),
        )

    # A known failure or a wrong subject is reported before a missing kind: the quorum is
    # incomplete either way, but a failure must not be read as merely unwitnessed.
    missing = [kind for kind in required_kinds if kind not in kinds_present]
    if missing:
        return Settlement(
            UNWITNESSED,
            subject,
            kinds_present,
            "no witness of kind(s) %s; %d witness(es) of %d kind(s) is not a quorum"
            % (", ".join(missing), len(collected), len(kinds_present)),
        )

    unknowns = [w for w in collected if w.outcome == UNKNOWN]
    if unknowns:
        return Settlement(
            DISPUTED,
            subject,
            kinds_present,
            "%s cannot say (%s); an absent verdict is not a passing one"
            % (unknowns[0].kind, unknowns[0].detail or "no detail"),
        )

    unexpected = [w for w in collected if w.outcome != SUCCESS]
    if unexpected:
        return Settlement(
            DISPUTED,
            subject,
            kinds_present,
            "%s reports an unrecognised outcome %r" % (unexpected[0].kind, unexpected[0].outcome),
        )

    return Settlement(
        SETTLED,
        subject,
        kinds_present,
        "%d witness(es) of %d independent kind(s) agree about %s"
        % (len(collected), len(kinds_present), subject),
    )


def require_settled(
    witnesses: Iterable[Witness],
    *,
    subject: str,
    required_kinds: Sequence[str] = DEFAULT_REQUIRED_KINDS,
) -> Settlement:
    """Raise unless the outcome settles."""
    settlement = settle(witnesses, subject=subject, required_kinds=required_kinds)
    if not settlement.ok:
        raise NotSettled("%s: %s" % (settlement.status, settlement.reason), verdict=settlement.verdict,
                         result=settlement)
    return settlement
