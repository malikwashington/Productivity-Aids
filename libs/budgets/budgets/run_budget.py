"""Cap side effects per logical run, latching on breach and counting prior attempts.

Capability
    Track effects against a budget scoped to the *logical* run rather than to an
    attempt: prior work is subtracted by identity from a ledger, the first breach
    latches, and a ledger that cannot be read refuses the run.

Design problem
    A budget on side effects is usually scoped to whatever identifier the caller
    minted at start-up.  A retry mints a new one, so the budget resets, and an
    operation bounded at a hundred effects performs a hundred per attempt.  The
    bound is real and the thing it bounds is not the thing anybody cared about.

    Two further properties decide whether the cap holds under failure:

      * a breach must latch.  Without a latch, the run that exceeded its budget
        can perform the next effect as soon as a concurrent completion lowers
        the count, and the breach is recorded many times or not at all.
      * an unreadable ledger must refuse.  Prior work that cannot be counted is
        not zero, and treating it as zero is exactly how the retry case above
        reappears: a run with no readable history believes it is the first.

    Counting by *identity* rather than by total matters too: two attempts that
    both performed effect ``x-7`` performed one effect, and summing their counts
    double-charges the budget and refuses work that should proceed.

Shape
    Budget(run_id, limit)
    open_budget(run_id, limit, *, prior) -> State
    charge(state, effect_id) -> (state, decision)

    ``prior`` is the set of effect identities earlier attempts of this run
    performed, or None for "could not be read", which refuses.

Deliberately not
    Does not perform or record an effect -- it decides whether one is permitted.
    Does not persist anything.  Does not sample a clock.  Does not unlatch.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where a durable
    budget was keyed on a session id that every retry re-minted.
"""

from __future__ import annotations

from typing import FrozenSet, NamedTuple, Optional, Sequence

from ground_rules.errors import EmptyInput, Unsatisfied
from ground_rules.require import require_count, require_sequence_not_str
from ground_rules.verdict import UNREADABLE

__all__ = ["PERMITTED", "ALREADY_DONE", "REFUSED_BUDGET", "REFUSED_LATCHED", "REFUSED_UNREADABLE", "PERMISSIVE",
           "State", "Decision", "UnreadableLedger", "open_budget", "charge"]

PERMITTED = "permitted"
ALREADY_DONE = "already-done"
REFUSED_BUDGET = "refused-budget-exhausted"
REFUSED_LATCHED = "refused-latched"
REFUSED_UNREADABLE = "refused-unreadable-ledger"

# Re-performing an effect the run already did is not a second effect, so it may proceed.
PERMISSIVE = frozenset({PERMITTED, ALREADY_DONE})


class State(NamedTuple):
    run_id: str
    limit: int
    done: FrozenSet[str]
    latched: bool
    latch_reason: str = ""

    @property
    def spent(self) -> int:
        return len(self.done)

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.spent)


class Decision(NamedTuple):
    outcome: str
    reason: str

    @property
    def may_proceed(self) -> bool:
        return self.outcome == PERMITTED


class UnreadableLedger(Unsatisfied):
    """Prior work could not be counted, so the run is refused."""

    def __init__(self, message: str) -> None:
        super().__init__(message, verdict=UNREADABLE)


def open_budget(
    run_id: str, limit: int, *, prior: Optional[Sequence[str]]
) -> State:
    """Open a budget for a logical run.

    ``prior=None`` means the ledger could not be read.  That raises: prior work
    that cannot be counted is not zero, and treating it as zero lets every retry
    believe it is the first attempt.
    """
    if not isinstance(run_id, str) or not run_id:
        raise EmptyInput(
            "a budget needs a logical run id that a retry reuses; an id minted per "
            "attempt resets the budget every time"
        )
    limit = require_count(limit, what="limit", minimum=1)
    if prior is None:
        raise UnreadableLedger(
            "the prior-work ledger for run %r could not be read; refusing the run "
            "rather than assuming no prior attempts" % run_id
        )

    done = frozenset(require_sequence_not_str(prior, what="prior"))
    if len(done) > limit:
        return State(
            run_id,
            limit,
            done,
            True,
            "prior attempts already performed %d effect(s) against a limit of %d"
            % (len(done), limit),
        )
    return State(run_id, limit, done, False, "")


def charge(state: State, effect_id: str) -> "tuple[State, Decision]":
    """Ask whether one effect may be performed, and record it if so.

    Effects are counted by identity: re-performing ``effect_id`` after a retry is
    not a second effect, and charging it twice refuses work that should proceed.
    """
    if not isinstance(effect_id, str) or not effect_id:
        raise EmptyInput("an effect must be identified, or it cannot be counted once")

    if state.latched:
        return state, Decision(
            REFUSED_LATCHED,
            "the budget latched: %s" % (state.latch_reason or "breached earlier"),
        )

    if effect_id in state.done:
        return state, Decision(
            ALREADY_DONE,
            "effect %r was already performed by this logical run; it is not a second "
            "effect" % effect_id,
        )

    if state.spent >= state.limit:
        latched = state._replace(
            latched=True,
            latch_reason="reached %d of %d effect(s) and refused %r"
            % (state.spent, state.limit, effect_id),
        )
        return latched, Decision(
            REFUSED_BUDGET,
            "the run has performed %d of its %d permitted effect(s); latching so a "
            "concurrent completion cannot reopen the budget" % (state.spent, state.limit),
        )

    advanced = state._replace(done=state.done | {effect_id})
    return advanced, Decision(
        PERMITTED,
        "effect %d of %d permitted for run %r" % (advanced.spent, state.limit, state.run_id),
    )
