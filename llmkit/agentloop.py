"""The model proposes, code decides: the control parts of a gather-judge-decide agent loop.

A retrieval agent asks a model three kinds of question: which candidates answer
(grades), what it needs (proposals), and whether it has enough (a verdict). Each reply
is a suggestion. Code checks its shape exactly, keeps only what it can verify, records
what it threw away and why, and falls back to a code-only answer when the reply is
unusable. The loop around those calls stops for a named reason, and every model call is
paid for against a ceiling that holds even with calls in flight.

  grade_reply(value, handles, ...)      a judge's grades, or an "unscored" fallback
  admit(entries, allowed, ...)          proposed values checked against a vocabulary
  admit_rows(rows, columns, ...)        proposed rows checked column by column
  settle_verdict(value, needs, ...)     the model's verdict, kept only where code agrees
  code_verdict(needs, state_of, ...)    the verdict from code alone
  Bounds / Spend                        rounds, calls, dollars and seconds, thread-safe
  estimate_cost(chars, price, ...)      a pre-call dollar estimate from prompt size
  fan_out(jobs, call, spend, ...)       parallel calls, each reserved before it is sent
  run_rounds(round_fn, spend, ...)      the bounded loop and why it stopped

Money is decimal strings throughout, as in `pricing`; a float is refused.
"""
from __future__ import annotations

import concurrent.futures
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from ._kit import pricing as _pricing

pricing = _pricing()

__all__ = ["GRADES", "STATES", "VERDICTS", "STOP_CAUSES", "grade_reply", "admit",
           "admit_rows", "settle_verdict", "code_verdict", "Bounds", "Spend",
           "estimate_cost", "fan_out", "run_rounds"]

GRADES = ("answers", "part", "related")
STATES = ("met", "partly", "not_met")
VERDICTS = ("enough", "gather_more", "cannot_answer")
# Why run_rounds stopped. "bounds" names the bound in the result's `bound` field;
# a round may also return its own cause (a tool server refusing, say).
STOP_CAUSES = ("bounds", "enough", "cannot_answer", "nothing_new", "unscored")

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


def _parse_grades(value, count, grades, flags, max_items):
    if not isinstance(value, dict) or set(value) != {"items", *flags}:
        return None
    if any(type(value[flag]) is not bool for flag in flags):
        return None
    items = value["items"]
    if not isinstance(items, list) or (max_items is not None and len(items) > max_items):
        return None
    parsed = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"n", "grade"}:
            return None
        number, grade = item["n"], item["grade"]
        # type() rather than isinstance: true is not candidate 1.
        if type(number) is not int or not 1 <= number <= count or number in parsed \
                or grade not in grades:
            return None
        parsed[number] = grade
    return parsed


def grade_reply(value, handles, *, grades=GRADES, flags=(), forward: int = 6,
                max_items: int | None = None, ungraded: str = "not_relevant",
                reason: str | None = None) -> dict:
    """A judge's grades for candidates shown to it numbered from 1, checked strictly.

    The reply must be exactly `{"items": [{"n": int, "grade": str}, ...], **flags}`:
    no extra or missing keys, each n in 1..len(handles) at most once, each grade in
    `grades` (best first), each flag a bool, at most `max_items` items. One bad item
    voids the whole reply, because a judge that miscounts once has probably
    misnumbered the rest. Pass `value=None` when the call itself failed.

    Scored: candidates the judge did not list get `ungraded`, and `forward` is up to
    `forward` handles, best grade first, in the judge's order within a grade.
    Unscored: every candidate is "unscored" and the first `forward` handles go forward
    in their original order, so a broken judge degrades to plain retrieval order.

    Returns `{"status": "scored"|"unscored", "grades": [{"handle", "grade"}],
    "flags": {flag: bool|None}, "forward": [...], "reason": ...}`."""
    handles = list(handles)
    parsed = None if value is None else _parse_grades(value, len(handles), grades,
                                                      tuple(flags), max_items)
    if parsed is None:
        return {
            "status": "unscored",
            "grades": [{"handle": h, "grade": "unscored"} for h in handles],
            "flags": {flag: None for flag in flags},
            "forward": handles[:forward],
            "reason": reason or ("no reply" if value is None else "invalid judge reply"),
        }
    best_first = [handles[n - 1] for grade in grades for n, g in parsed.items() if g == grade]
    return {
        "status": "scored",
        "grades": [{"handle": h, "grade": parsed.get(n, ungraded)}
                   for n, h in enumerate(handles, 1)],
        "flags": {flag: value[flag] for flag in flags},
        "forward": best_first[:forward],
        "reason": reason,
    }


def _check(allowed, entry):
    """The canonical form of `entry` if `allowed` accepts it, else None."""
    if callable(allowed):
        return allowed(entry)
    try:
        return entry if entry in allowed else None
    except TypeError:       # an unhashable entry tested against a set
        return None


def _key(value):
    try:
        hash(value)
        return value
    except TypeError:
        return repr(value)


def admit(entries, allowed, *, field: str, limit: int | None = None) -> tuple:
    """`(kept, dropped)`: the proposed values `allowed` accepts, and what was not kept.

    `allowed` is a collection (membership) or a callable returning the value's
    canonical form, or None to reject it; a lookup that maps a name to an id goes
    there. Duplicates (by canonical form) and values past `limit` are dropped too.
    Each dropped row is `{"field", "value", "reason"}`, reason one of not_a_list,
    not_allowed, duplicate, over_limit, so a run log shows what the model asked for
    and did not get."""
    if not isinstance(entries, list):
        return [], [{"field": field, "value": entries, "reason": "not_a_list"}]
    kept, seen, dropped = [], set(), []
    for entry in entries:
        canonical = _check(allowed, entry)
        if canonical is None:
            reason = "not_allowed"
        elif _key(canonical) in seen:
            reason = "duplicate"
        elif limit is not None and len(kept) >= limit:
            reason = "over_limit"
        else:
            seen.add(_key(canonical))
            kept.append(canonical)
            continue
        dropped.append({"field": field, "value": entry, "reason": reason})
    return kept, dropped


def admit_rows(rows, columns: dict, *, field: str = "rows", optional=(),
               limit: int | None = None) -> tuple:
    """`(kept, dropped)` for proposed rows, each checked column by column.

    `columns` maps a column name to what `admit` takes as `allowed`; the row's value in
    that column must pass, and is replaced by its canonical form. A column named in
    `optional` may also be None or absent. Columns not in `columns` pass through
    unchecked. A row failing any column is dropped whole, with `"column"` naming the
    first that failed. Rows past `limit` kept rows are dropped as over_limit."""
    if not isinstance(rows, list):
        return [], [{"field": field, "value": rows, "reason": "not_a_list"}]
    kept, dropped = [], []
    for row in rows:
        if not isinstance(row, dict):
            dropped.append({"field": field, "value": row, "reason": "not_an_object"})
            continue
        clean, failed = dict(row), None
        for column, allowed in columns.items():
            value = row.get(column)
            if value is None and column in optional:
                clean[column] = None
                continue
            canonical = _check(allowed, value)
            if canonical is None:
                failed = column
                break
            clean[column] = canonical
        if failed is not None:
            dropped.append({"field": field, "value": row, "reason": "not_allowed",
                            "column": failed})
        elif limit is not None and len(kept) >= limit:
            dropped.append({"field": field, "value": row, "reason": "over_limit"})
        else:
            kept.append(clean)
    return kept, dropped


def _readable_verdict(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"needs", "verdict"}
            and value["verdict"] in VERDICTS and isinstance(value["needs"], list)
            and all(isinstance(row, dict) and set(row) == {"id", "state", "next"}
                    and isinstance(row["id"], str) and row["state"] in STATES
                    for row in value["needs"]))


def settle_verdict(value, needs, *, agree=None, valid_next=None, reason: str | None = None,
                   enough_when=("met",)) -> dict:
    """The model's sufficiency verdict, counted only where code agrees.

    `value` is `{"verdict": one of VERDICTS, "needs": [{"id", "state", "next"}]}`, with
    exact keys; anything else (or None, for a failed call) is "unscored" and the caller
    should use `code_verdict`. `needs` are the caller's need objects, each with an "id".

    Per need: a row for an unknown or repeated id is dropped. A `next` suggestion is
    dropped when the state is "met" or `valid_next(need, suggestion)` says no.
    `agree(need, model_state, suggestion)` returns the state code accepts, or a
    `(state, suggestion)` pair; that is where code downgrades a "met" it cannot
    confirm. A need the model did not report is "not_met".

    The verdict: "cannot_answer" from the model stands (code cannot show that an answer
    exists); otherwise it is "enough" only if every need's settled state is in
    `enough_when`, else "gather_more". Returns `{"status", "needs": [{"id", "state",
    "model_state", "next"}], "verdict", "model_verdict", "overridden", "dropped",
    "missing", "reason"}`."""
    if not _readable_verdict(value):
        return {"status": "unscored", "needs": [], "verdict": None, "model_verdict": None,
                "overridden": False, "dropped": [], "missing": [],
                "reason": reason or ("no reply" if value is None else "invalid verdict reply")}
    by_id = {need["id"]: need for need in needs}
    reported, rows, dropped = {}, [], []
    for row in value["needs"]:
        need_id = row["id"]
        if need_id not in by_id or need_id in reported:
            dropped.append({"value": row, "reason": "unknown_need" if need_id not in by_id
                            else "duplicate"})
            continue
        need, model_state, suggestion = by_id[need_id], row["state"], row["next"]
        if suggestion is not None and (model_state == "met" or (
                valid_next is not None and not valid_next(need, suggestion))):
            dropped.append({"value": row, "reason": "next_rejected"})
            suggestion = None
        state = model_state
        if agree is not None:
            agreed = agree(need, model_state, suggestion)
            state, suggestion = agreed if isinstance(agreed, tuple) else (agreed, suggestion)
            if state not in STATES:
                raise ValueError(f"agree returned {state!r}, not one of {STATES}")
        reported[need_id] = {"id": need_id, "state": state, "model_state": model_state,
                             "next": suggestion}
    missing = [need["id"] for need in needs if need["id"] not in reported]
    for need in needs:
        rows.append(reported.get(need["id"]) or {"id": need["id"], "state": "not_met",
                                                 "model_state": None, "next": None})
    model_verdict = value["verdict"]
    if model_verdict == "cannot_answer":
        verdict = model_verdict
    else:
        verdict = "enough" if all(r["state"] in enough_when for r in rows) else "gather_more"
    return {"status": "scored", "needs": rows, "verdict": verdict,
            "model_verdict": model_verdict, "overridden": verdict != model_verdict,
            "dropped": dropped, "missing": missing, "reason": reason}


def code_verdict(needs, state_of, *, enough_when=("met",)) -> dict:
    """The verdict from code alone, for when the model's is unscored or not asked for.

    `state_of(need)` returns a state from STATES, or `(state, next)`. Same result shape
    as `settle_verdict`, with status "code"; use the same `enough_when` for both so a
    fallback is not more lenient than the model path."""
    rows = []
    for need in needs:
        got = state_of(need)
        state, suggestion = got if isinstance(got, tuple) else (got, None)
        if state not in STATES:
            raise ValueError(f"state_of returned {state!r}, not one of {STATES}")
        rows.append({"id": need["id"], "state": state, "model_state": None, "next": suggestion})
    verdict = "enough" if all(r["state"] in enough_when for r in rows) else "gather_more"
    return {"status": "code", "needs": rows, "verdict": verdict, "model_verdict": None,
            "overridden": False, "dropped": [], "missing": [], "reason": None}


@dataclass(frozen=True)
class Bounds:
    """Limits for one task. `calls=None` means no cap on model calls."""
    rounds: int = 3
    calls: int | None = None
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

    A call is `reserve`d at its estimated cost before it is sent and `settle`d with its
    real cost after. Reserved money counts against the ceiling, so calls in flight
    cannot together overshoot it. Once a reservation is refused the task stays stopped,
    so a cheaper call after an expensive refusal does not slip through."""

    def __init__(self, bounds: Bounds, *, clock=time.monotonic):
        self.bounds = bounds
        self.ceiling = _money(bounds.cost_usd)
        self.clock = clock
        self.started = clock()
        self._lock = threading.Lock()
        self._spent = Decimal(0)
        self._reserved = Decimal(0)
        self._calls = 0
        self.stopped = None          # the bound that stopped the task, once one has

    def _bound_hit(self, estimate: Decimal) -> str | None:
        if self.clock() - self.started >= self.bounds.seconds:
            return "seconds"
        if self.bounds.calls is not None and self._calls >= self.bounds.calls:
            return "calls"
        if self._spent + self._reserved + estimate > self.ceiling:
            return "cost_usd"
        return None

    def reserve(self, estimate="0", *, stop: bool = True) -> Decimal | None:
        """Hold `estimate` dollars and one call; the held amount, to pass to `settle`, or
        None when a bound would be crossed. `stop=False` refuses without stopping the
        task, for a caller that will wait for calls in flight and try again."""
        estimate = _money(estimate)
        with self._lock:
            if self.stopped is not None:
                return None
            hit = self._bound_hit(estimate)
            if hit is not None:
                if stop or hit != "cost_usd" or not self._reserved:
                    self.stopped = hit
                return None
            self._reserved += estimate
            self._calls += 1
            return estimate

    def settle(self, reserved: Decimal, actual=None) -> None:
        """Replace a reservation with what the call cost. `actual=None` (a provider that
        reported no usage, or a call that raised) is charged at the estimate: a call
        whose cost is unknown is not free."""
        actual = reserved if actual is None else _money(actual)
        with self._lock:
            self._reserved -= reserved
            self._spent += actual

    def charge(self, amount) -> None:
        """Add a cost that was not reserved, such as a call made outside `fan_out`."""
        amount = _money(amount)
        with self._lock:
            self._spent += amount
            self._calls += 1

    def check(self) -> str | None:
        """Stop the task if time, calls or money have run out; the bound, or None."""
        with self._lock:
            if self.stopped is None:
                hit = self._bound_hit(Decimal(0))
                if hit is None and self._spent + self._reserved >= self.ceiling:
                    hit = "cost_usd"
                self.stopped = hit
            return self.stopped

    def summary(self) -> dict:
        with self._lock:
            return {"calls": self._calls, "cost_usd": _usd(self._spent),
                    "reserved_usd": _usd(self._reserved),
                    "seconds": self.clock() - self.started, "stopped": self.stopped}


def estimate_cost(prompt_chars: int, price: dict, *, max_output_tokens: int = 0,
                  chars_per_token="3.5") -> str:
    """A pre-call estimate in USD from the prompt's length in characters: input at the
    `pricing` entry's `input` rate, plus `max_output_tokens` at its `output` rate,
    rounded up to the micro-dollar. Characters per token varies by language and
    tokenizer; 3.5 is a deliberately low guess for English, so the estimate errs high.
    Leaving output out under-reserves for a chatty model."""
    errors = pricing.validate_price(price)
    if errors:
        raise ValueError("price: " + "; ".join(errors))
    tokens = Decimal(int(prompt_chars)) / _money(chars_per_token)
    micro = tokens * Decimal(price["input"]) \
        + Decimal(int(max_output_tokens)) * Decimal(price["output"])
    return _usd(micro.scaleb(-6))


def fan_out(jobs, call, spend: Spend, *, estimate=lambda job: "0", cost=None,
            max_workers: int = 4) -> list:
    """Run `call(job)` for each job on a thread pool, reserving each one's estimated
    cost before it is submitted. One result per job, in job order:

      {"status": "done", "result": ..., "cost_usd": ...}
      {"status": "error", "error": exc, "cost_usd": ...}     charged at the estimate
      {"status": "skipped", "reason": bound}                   never sent

    `cost(result)` reads the real cost from a result (a decimal string, or None if
    unknown). When the ceiling is reached only because of calls in flight, it waits for
    them to settle and tries once more, since estimates usually run high. After a refusal
    every later job is skipped."""
    jobs = list(jobs)
    results = [None] * len(jobs)

    def run(index, job, held):
        # Settled inside the worker, not in a done-callback: wait() can return before
        # callbacks run, and the retry below must see the settled amounts.
        try:
            result = call(job)
            actual = cost(result) if cost is not None else None
            charged = held if actual is None else _money(actual)
        except Exception as exc:
            spend.settle(held)
            results[index] = {"status": "error", "error": exc, "cost_usd": _usd(held)}
            return
        spend.settle(held, charged)
        results[index] = {"status": "done", "result": result, "cost_usd": _usd(charged)}

    pending = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for index, job in enumerate(jobs):
            guess = estimate(job)
            held = spend.reserve(guess, stop=False)
            if held is None and spend.stopped is None:
                concurrent.futures.wait(pending)
                held = spend.reserve(guess)
            if held is None:
                results[index] = {"status": "skipped", "reason": spend.stopped}
                continue
            pending.append(pool.submit(run, index, job, held))
    return results


def run_rounds(round_fn, spend: Spend) -> dict:
    """Run `round_fn(round_no, rounds_left, spend)` until something stops it.

    A round returns a dict with any of: `verdict` (the string from settle_verdict or
    code_verdict; None when unscored), `found` (keys of the evidence it turned up; only
    keys not seen in an earlier round count as new), `stop` (a cause of its own). After
    each round, first match wins: a reservation was refused ("bounds"), the round's own
    stop, "enough" or "cannot_answer", an unscored verdict ("unscored"), nothing new
    ("nothing_new"), the last round ("bounds", bound "rounds"), no time, calls or money
    left for another round ("bounds"). A verdict reached on the last affordable call
    therefore still counts.

    Returns `{"stopped": cause, "bound": which bound or None, "rounds": [...],
    "calls", "cost_usd", "reserved_usd", "seconds"}`."""
    rounds, seen = [], set()
    limit = spend.bounds.rounds
    stopped = bound = None
    if spend.check() is not None:
        stopped, bound = "bounds", spend.stopped
    round_no = 0
    while stopped is None:
        round_no += 1
        rounds_left = max(0, limit - round_no)
        result = round_fn(round_no, rounds_left, spend) or {}
        rounds.append(result)
        new = {_key(item) for item in result.get("found") or ()} - seen
        seen |= new
        verdict = result.get("verdict", "gather_more")
        if spend.stopped is not None:
            stopped, bound = "bounds", spend.stopped
        elif result.get("stop"):
            stopped = result["stop"]
        elif verdict in ("enough", "cannot_answer"):
            stopped = verdict
        elif verdict is None:
            stopped = "unscored"
        elif not new:
            stopped = "nothing_new"
        elif rounds_left == 0:
            stopped, bound = "bounds", "rounds"
        elif spend.check() is not None:
            stopped, bound = "bounds", spend.stopped
    summary = spend.summary()
    summary.pop("stopped")
    return {"stopped": stopped, "bound": bound, "rounds": rounds, **summary}
