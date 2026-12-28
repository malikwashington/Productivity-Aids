"""In-memory spend for one task: calls, dollars and seconds against a Bounds, shared by its threads.

A call is reserved at its estimated cost before it is sent and settled with its real cost after,
all under one lock, so calls in flight cannot together overshoot the ceiling. This lock covers
threads only; for a budget shared between processes use `spend.ledger.LedgerSpend`.

The `calls` bound counts distinct call ids through `budgets.run_budget`, so a retried call
(`call_id` seen before, here or in `prior_calls`) is not a second call. A reservation without a
`call_id` gets a fresh id and so always counts. A budget is opened only when `calls` is set;
`calls=0` refuses every reservation without opening one.

`prior_calls=None` means the earlier attempts' calls could not be read. With a `calls` bound,
`run_budget.open_budget` then raises `UnreadableLedger`, which is let through unchanged: it is a
ground-rules `Unsatisfied` (a CLI maps it to exit 1, the world is not as required), not a
ValueError (exit 2, bad input).

Money is decimal strings, Decimals or ints; a float is refused. `_money` and `_usd` are the
money helpers llmkit's agentloop imports from here.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Optional, Sequence

from budgets import run_budget

__all__ = ["Bounds", "Spend"]

_MICRO = Decimal("0.000001")


def _money(value) -> Decimal:
    if isinstance(value, float) or isinstance(value, bool):
        raise TypeError("money must be a decimal string, Decimal or int, not "
                        f"{type(value).__name__}")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"money must be a non-negative amount, got {value!r}")
    return amount


def _usd(amount: Decimal) -> str:
    return format(amount.quantize(_MICRO, rounding=ROUND_CEILING), "f")


@dataclass(frozen=True)
class Bounds:
    """Limits for one task. `calls=None` means no cap on model calls."""
    rounds: int = 3
    calls: Optional[int] = None
    cost_usd: str = "1.00"
    seconds: float = 120.0

    def __post_init__(self):
        if type(self.rounds) is not int or self.rounds < 1:
            raise ValueError(f"rounds must be a positive int, got {self.rounds!r}")
        if self.calls is not None and (type(self.calls) is not int or self.calls < 0):
            raise ValueError(f"calls must be None or a non-negative int, got {self.calls!r}")
        _money(self.cost_usd)
        if not self.seconds > 0:
            raise ValueError(f"seconds must be positive, got {self.seconds!r}")


class Spend:
    """Calls, dollars and time used against a Bounds, shared by every thread of a task.

    Reserved money counts against the ceiling. Once a reservation is refused the task stays
    stopped, so a cheaper call after an expensive refusal does not slip through. `run_id` names
    the logical run for the call cap (one is generated when empty), and `prior_calls` are the
    call ids earlier attempts of that run already made."""

    def __init__(self, bounds: Bounds, *, clock=time.monotonic, run_id: str = "",
                 prior_calls: Optional[Sequence[str]] = ()):
        if not isinstance(run_id, str):
            raise TypeError(f"run_id must be a str, got {type(run_id).__name__}")
        self.bounds = bounds
        self.ceiling = _money(bounds.cost_usd)
        self.clock = clock
        self.run_id = run_id or uuid.uuid4().hex
        self._budget = None
        if bounds.calls:
            self._budget = run_budget.open_budget(self.run_id, bounds.calls, prior=prior_calls)
        self._prior = self._budget.done if self._budget is not None else frozenset()
        self.started = clock()
        self._lock = threading.Lock()
        self._spent = Decimal(0)
        self._reserved = Decimal(0)
        self._calls = set()          # call ids this Spend granted, not counting prior attempts'
        self.stopped = None          # the bound that stopped the task, once one has

    def _calls_left(self) -> bool:
        if self.bounds.calls is None:
            return True
        if self._budget is None:     # calls == 0
            return False
        return not self._budget.latched and self._budget.spent < self._budget.limit

    def _admit_call(self, call_id: str):
        """(granted, budget state to keep if every other bound passes). Pure: nothing changes."""
        if self.bounds.calls is None:
            return True, None
        if self._budget is None:
            return False, None
        state, decision = run_budget.charge(self._budget, call_id)
        return decision.outcome in run_budget.PERMISSIVE, state

    def _count(self, call_id: str, state) -> None:
        if state is not None:
            self._budget = state
        if call_id not in self._prior:
            self._calls.add(call_id)

    def reserve(self, estimate="0", *, stop: bool = True,
                call_id: Optional[str] = None) -> Optional[Decimal]:
        """Hold `estimate` dollars and one call; the held amount, to pass to `settle`, or
        None when a bound would be crossed. `stop=False` refuses without stopping the
        task, for a caller that will wait for calls in flight and try again. A `call_id`
        seen before is granted without counting a second call."""
        estimate = _money(estimate)
        call_id = call_id or uuid.uuid4().hex
        with self._lock:
            if self.stopped is not None:
                return None
            hit, state = None, None
            if self.clock() - self.started >= self.bounds.seconds:
                hit = "seconds"
            else:
                granted, state = self._admit_call(call_id)
                if not granted:
                    hit = "calls"
                elif self._spent + self._reserved + estimate > self.ceiling:
                    hit = "cost_usd"
            if hit is not None:
                if stop or hit != "cost_usd" or not self._reserved:
                    self.stopped = hit
                return None
            self._count(call_id, state)
            self._reserved += estimate
            return estimate

    def settle(self, reserved: Decimal, actual=None) -> None:
        """Replace a reservation with what the call cost. `actual=None` (a provider that
        reported no usage, or a call that raised) is charged at the estimate: a call
        whose cost is unknown is not free."""
        actual = reserved if actual is None else _money(actual)
        with self._lock:
            self._reserved -= reserved
            self._spent += actual

    def charge(self, amount, *, call_id: Optional[str] = None) -> None:
        """Add a cost that was not reserved, such as a call made outside `fan_out`. The call
        was already made, so it is counted even past the cap, and later reservations stop."""
        amount = _money(amount)
        call_id = call_id or uuid.uuid4().hex
        with self._lock:
            self._spent += amount
            _, state = self._admit_call(call_id)
            self._count(call_id, state)

    def check(self) -> Optional[str]:
        """Stop the task if time, calls or money have run out; the bound, or None."""
        with self._lock:
            if self.stopped is None:
                if self.clock() - self.started >= self.bounds.seconds:
                    self.stopped = "seconds"
                elif not self._calls_left():
                    self.stopped = "calls"
                elif self._spent + self._reserved >= self.ceiling:
                    self.stopped = "cost_usd"
            return self.stopped

    def summary(self) -> dict:
        with self._lock:
            return {"calls": len(self._calls), "cost_usd": _usd(self._spent),
                    "reserved_usd": _usd(self._reserved),
                    "seconds": self.clock() - self.started, "stopped": self.stopped}
