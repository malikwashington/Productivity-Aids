"""Distinguish "did not start" from "may already have happened".

Capability
    Classify the outcome of an attempted side effect into landed, not-landed, or
    may-have-landed -- where only an error proven to precede the effect counts as
    not-landed, and everything else is owned by reconciliation.

Design problem
    A call that creates, sends, charges or deletes something fails, and the
    failure is read as "it did not happen".  For one narrow class of errors that
    is true: the request was rejected before reaching the thing that acts -- a
    validation error, a refused connection, an authentication failure.  For every
    other class it is a guess:

      * a timeout means the request may have been received, acted on, and the
        acknowledgement lost.
      * a connection reset mid-flight means the same.
      * a 5xx response means the effect may have occurred before the error.

    Retrying any of those as though nothing happened is how one payment becomes
    two.  Treating them as failures is how a successful effect gets no record.
    The only correct handling is a third outcome that neither retries nor
    forgets, and is reconciled against the far side.

    The plan must also be persisted *before* the call.  An effects record written
    after the call returns does not exist for exactly the failures that need it:
    the process that was going to write it is the one that died.

Shape
    Plan(effect_id, subject, persisted)
    classify(plan, *, error=None, proven_pre_effect=False,
             acknowledged=False) -> Outcome

    Outcomes: LANDED, NOT_LANDED, MAY_HAVE_LANDED.

Deliberately not
    Does not retry, call, or reconcile.  Does not infer ``proven_pre_effect``
    from an exception type -- the caller knows which of its errors are raised
    before the effect, and guessing here would recreate the defect.  Does not
    classify at all without a persisted plan.

Evidence
    Failure class 1 (silent wrong result) and class 5.  Observed where a plan row
    was written after dispatch returned, so every crashed dispatch left no trace
    of an effect that may have occurred.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

LANDED = "landed"
NOT_LANDED = "not-landed"
MAY_HAVE_LANDED = "may-have-landed"


class Plan(NamedTuple):
    effect_id: str
    subject: str
    persisted: bool  # was the plan durably recorded BEFORE the call?


class Outcome(NamedTuple):
    state: str
    effect_id: str
    subject: str
    reason: str
    needs_reconciliation: bool

    @property
    def safe_to_retry(self) -> bool:
        """Only a proven pre-effect failure is safe to retry blindly."""
        return self.state == NOT_LANDED


class PlanNotPersisted(ValueError):
    """The plan was not recorded before the call, so no outcome can be classified."""


def classify(
    plan: Plan,
    *,
    error: Optional[BaseException] = None,
    proven_pre_effect: bool = False,
    acknowledged: bool = False,
) -> Outcome:
    """Classify one attempted effect.

    ``proven_pre_effect`` must be set by the caller, which knows which of its own
    errors are raised strictly before the effect could occur.  Inferring it from
    an exception type here would reintroduce the guess this exists to remove.
    """
    if not plan.effect_id:
        raise ValueError("an effect must be identified before it is attempted")
    if not plan.persisted:
        raise PlanNotPersisted(
            "the plan for %r was not persisted before the call; the process that "
            "would have written it afterwards is the one that dies in exactly the "
            "failures this classification exists for" % plan.effect_id
        )

    if error is None:
        if acknowledged:
            return Outcome(
                LANDED,
                plan.effect_id,
                plan.subject,
                "the far side acknowledged the effect",
                False,
            )
        return Outcome(
            MAY_HAVE_LANDED,
            plan.effect_id,
            plan.subject,
            "the call returned without an error and without an acknowledgement; "
            "an unacknowledged success is not a confirmed one",
            True,
        )

    if proven_pre_effect:
        return Outcome(
            NOT_LANDED,
            plan.effect_id,
            plan.subject,
            "the call failed before the effect could occur (%s: %s); this is the only "
            "class that is safe to retry blindly"
            % (type(error).__name__, error),
            False,
        )

    return Outcome(
        MAY_HAVE_LANDED,
        plan.effect_id,
        plan.subject,
        "the call failed in a way that does not prove the effect was avoided (%s: %s); "
        "retrying it may repeat the effect and discarding it may lose the record, so "
        "reconciliation owns it" % (type(error).__name__, error),
        True,
    )


def reconciliation_queue(outcomes) -> tuple:
    """The outcomes a reconciliation pass must resolve against the far side."""
    return tuple(outcome for outcome in outcomes if outcome.needs_reconciliation)
