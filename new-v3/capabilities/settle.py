"""Capability: a poll loop with three outcomes -- reached, refused, could-not-tell -- so an unreadable
probe never becomes success.

Design problem:
    Waiting for something to finish is written as a loop over a boolean: poll, and if it is done, return
    True. That shape has two outcomes and the world has three, so "I could not tell" has to be mapped
    onto one of them -- and it is almost always mapped onto success, because the loop's exit condition is
    "not failed yet" and the timeout is the only other path.

    Every one of these reads as success in a two-outcome loop: expired credentials, a throttled response,
    no network, output the parser could not read, a status field the provider renamed, and a check
    pointed at a population that turned out to be empty. The job reports that the deployment settled, or
    the index built, or the cluster came up, and nothing did.

    So the probe has to report two things -- the state it saw, *and* whether that reading was
    authoritative -- and the loop treats them differently. Only an authoritative terminal-ok state is
    success. An unauthoritative reading is counted against a budget, and exhausting that budget is its
    own outcome: not a timeout, not a failure of the thing being waited on, but a failure to observe it.
    Those three have different fixes, and collapsing them is why "it timed out" is such a useless alert.

    The vacuous guard belongs here too. A settle over an expected count of zero has nothing to wait for,
    and returning success is the empty-population failure in its purest form.

Shape:
    REACHED / REFUSED / UNREADABLE / TIMED_OUT
    Settled(outcome, state, reason, probes)
      .ok
    settle(probe, *, terminal_ok, terminal_bad, expected=1, wait_seconds, poll_seconds,
           unknown_budget=5, clock=monotonic, nap=sleep) -> Settled

    probe() -> (state, is_authoritative)

Deliberately not:
    - It does not know your states. `terminal_ok` and `terminal_bad` are parameters, because every
      provider spells them differently and a built-in list would be wrong for the next one.
    - It does not decide whether a reading is authoritative. Only the probe can tell a real "pending"
      from a throttle or a parse failure, and guessing from the outside is the original bug.
    - It does not log, retry the operation, or cancel it. It observes and reports.
    - It never lets an unauthoritative probe become success, under any budget. The budget bounds how long
      it keeps trying to see, not whether blindness can pass.

Evidence:
    Failure class 1 (something unobserved reporting success). Drawn from a survey naming expired
    credentials, throttling, absent network, unparseable output and an empty population as the cases a
    two-outcome poll maps onto success -- alongside the observation that the surrounding convention fixed
    exit codes 0/1/2 with "bad input" colliding with "could not verify", collapsing the very distinction
    its best module drew.
"""
from __future__ import annotations

from time import monotonic, sleep
from typing import Callable, FrozenSet, NamedTuple, Tuple

__all__ = ["REACHED", "REFUSED", "UNREADABLE", "TIMED_OUT", "Settled", "settle"]

#: An authoritative probe saw a terminal-ok state.
REACHED = "reached"
#: An authoritative probe saw a terminal-bad state. The thing failed.
REFUSED = "refused"
#: Too many probes could not be read. The thing's state is unknown -- not failed, unobserved.
UNREADABLE = "unreadable"
#: The wait ran out while the state was still non-terminal.
TIMED_OUT = "timed-out"


class Settled(NamedTuple):
    """The outcome, the last state seen, why, and how many probes it took.

    `probes` is worth recording: a settle that reached its goal on the fortieth poll and one that reached
    it on the first are both successes and only one of them is healthy.
    """

    outcome: str
    state: str
    reason: str
    probes: int

    @property
    def ok(self) -> bool:
        """True only for REACHED. The other three are not success, including UNREADABLE."""
        return self.outcome == REACHED


def settle(
    probe: Callable[[], Tuple[str, bool]],
    *,
    terminal_ok: FrozenSet[str],
    terminal_bad: FrozenSet[str],
    expected: int = 1,
    wait_seconds: float = 300.0,
    poll_seconds: float = 5.0,
    unknown_budget: int = 5,
    clock: Callable[[], float] = monotonic,
    nap: Callable[[float], None] = sleep,
) -> Settled:
    """Poll until the state is terminal, the wait runs out, or the probe stops being readable.

    `probe` returns `(state, is_authoritative)`. An unauthoritative reading never ends the loop with
    success, whatever state it reports -- a throttled response that happens to echo "SUCCEEDED" is not
    evidence of anything.

    `expected` is how many things are being waited on. Zero returns UNREADABLE immediately: a settle over
    nothing has nothing to observe, and reporting success is the empty-population failure.

    `clock` and `nap` are injected so the loop is testable without real time. They must be consistent --
    a fake clock with a real sleep makes a test that passes slowly and a fake sleep with a real clock
    makes one that spins.

    Raises ValueError when a state appears in both terminal sets, since the loop's verdict would then
    depend on the order the sets are checked.
    """
    both = terminal_ok & terminal_bad
    if both:
        raise ValueError(
            f"state(s) {', '.join(sorted(both))} are both terminal-ok and terminal-bad; "
            "the verdict would depend on check order"
        )
    if not terminal_ok:
        raise ValueError("terminal_ok must name at least one state, or nothing can succeed")
    if unknown_budget < 0:
        raise ValueError(f"unknown_budget must not be negative, got {unknown_budget}")

    if expected <= 0:
        return Settled(
            outcome=UNREADABLE,
            state="",
            reason="nothing to wait for (expected count is 0); this is not success",
            probes=0,
        )

    deadline = clock() + wait_seconds
    unknowns = 0
    probes = 0
    state = ""

    while True:
        state, authoritative = probe()
        probes += 1

        if not authoritative:
            unknowns += 1
            if unknowns > unknown_budget:
                return Settled(
                    outcome=UNREADABLE,
                    state=state,
                    reason=(
                        f"could not determine the state after {unknowns} unreadable probe(s); "
                        "the thing being waited on is unobserved, not failed"
                    ),
                    probes=probes,
                )
        elif state in terminal_ok:
            return Settled(outcome=REACHED, state=state, reason="terminal-ok observed", probes=probes)
        elif state in terminal_bad:
            return Settled(outcome=REFUSED, state=state, reason="terminal-bad observed", probes=probes)

        if clock() >= deadline:
            return Settled(
                outcome=TIMED_OUT,
                state=state,
                reason=f"still {state!r} after {wait_seconds:.0f}s",
                probes=probes,
            )
        nap(poll_seconds)
