"""Capability: total metered usage from records that repeat, without double-counting and without
dropping the ones that arrive outside the expected flow.

Design problem:
    Anything metered -- tokens, API calls, bytes, billable seconds -- gets totalled by summing usage
    off a stream of records. Two properties of real streams make the naive sum wrong in opposite
    directions, and both are quiet.

    - **The same usage is reported more than once.** A provider attaches the call's usage to every
      content block of a multi-part response, a webhook is delivered twice, a log line is emitted per
      retry of one underlying operation. Summing every record multiplies the total by however many
      parts that response happened to have -- so the inflation is *variable*, which is why it never
      looks like a constant factor anyone would notice. It looks like usage went up.
    - **Some usage arrives with no place to put it.** A lifecycle hook fires without its matching
      opening event: a continuation after an interrupted turn, a retry whose request was never
      staged, a callback for work started before the meter existed. The tidy implementation ignores
      those, because there is nowhere to attribute them -- and silently under-reports exactly the
      pathological sessions that most need measuring.

    The two fixes pull against each other, which is why they belong in one place: deduplicate by the
    identity the *provider* assigned to the unit of work, and keep an unattributed record under an
    explicit bucket rather than discarding it. The total then says how much was used and how much of
    it could not be placed, instead of quietly being wrong either way.

    Two smaller rules come from the same reasoning. Counters are summed independently and never
    collapsed into one number -- cached and uncached input are priced differently and a single
    "tokens" figure cannot be unpicked later. And no price table lives here: a rate recorded at
    measurement time is a rate that will be wrong, and a unit count is a fact that stays true.

Shape:
    UNATTRIBUTED                              -- the bucket for usage with no owner
    Usage(counters, records, duplicates, unattributed)
      .total(counter) / .totals()
      .per_owner(counter)
    Meter(counters)
      .add(record_id, counters, owner=None)   -> bool (False when it was a repeat)
      .result()                               -> Usage

Deliberately not:
    - It does not price anything. Counts are facts; rates change and belong wherever the invoice is
      reconciled. A total computed with last quarter's prices is worse than no total.
    - It does not parse provider payloads. Pulling four integers out of a response is a one-liner that
      differs per provider; the counting rule does not.
    - It does not persist or aggregate across processes. Totalling many runs is a second, easier job
      and keeping it out means this can be tested without a store.
    - It does not reconcile against the provider's own billing. It cannot see it; where both exist,
      compare them and treat a gap as a finding rather than reconciling silently.
    - It does not drop a record it cannot attribute. See above -- that is the whole point.

Evidence:
    Failure class 1 (a silent wrong result). Drawn from a session recorder that sums four token
    counters per turn and must "de-duplicate each assistant message's usage by message id (the
    transcript repeats it on every content block)", and which records a continuation with no staged
    prompt as its own turn "so its tokens are kept". It deliberately holds no price table, on the
    grounds that the telemetry collector owns cost.
"""
from __future__ import annotations

from typing import Any, Dict, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Sequence

from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_names

__all__ = ["UNATTRIBUTED", "Usage", "Meter"]

# UNATTRIBUTED is an owner key, not a judgement state, so it maps to no verdict.
STATES = ()

#: Owner key for usage that arrived with nothing to attribute it to. A named bucket rather than a
#: silent discard, so an under-report is visible as a number instead of as an absence.
UNATTRIBUTED = "__unattributed__"


class Usage(NamedTuple):
    """The totals, and the honesty figures beside them.

    `duplicates` is how many repeated records were refused -- a number worth printing, because a
    sudden rise in it usually means the provider changed its response shape rather than that usage
    changed. `unattributed` is how many records had no owner.
    """

    counters: Dict[str, Dict[Hashable, int]]
    records: int
    duplicates: int
    unattributed: int

    def total(self, counter: str) -> int:
        """The grand total for one counter across every owner."""
        if counter not in self.counters:
            raise KeyError(f"{counter!r} is not a declared counter")
        return sum(self.counters[counter].values())

    def totals(self) -> Dict[str, int]:
        """Every counter's grand total, kept separate -- never summed into one figure."""
        return {name: self.total(name) for name in self.counters}

    def per_owner(self, counter: str) -> Dict[Hashable, int]:
        """One counter broken down by owner, including the unattributed bucket if non-empty."""
        if counter not in self.counters:
            raise KeyError(f"{counter!r} is not a declared counter")
        return dict(self.counters[counter])


class Meter:
    """Accumulates usage, refusing a record id it has already seen.

    `counters` declares the counters up front, so a typo in a counter name at call time is an error
    rather than a new counter nobody reads. Declaring them also means a counter that never appears
    still reports zero, which is a real answer -- "no cache reads happened" rather than "cache reads
    were not measured".
    """

    def __init__(self, counters: Sequence[str]) -> None:
        self._counters: List[str] = list(require_names(counters, what="counters"))
        self._totals: Dict[str, Dict[Hashable, int]] = {name: {} for name in self._counters}
        self._seen: set = set()
        self._records = 0
        self._duplicates = 0
        self._unattributed = 0

    def add(
        self,
        record_id: Hashable,
        counters: Mapping[str, Any],
        owner: Optional[Hashable] = None,
    ) -> bool:
        """Add one record's usage. Returns False if this `record_id` was already counted.

        `record_id` must be the identity the *provider* gave the unit of work -- a message id, a
        request id, an invocation id. An id generated locally per record defeats the whole mechanism,
        because the repeats will each get a fresh one; if the provider gives you nothing, say so and
        fix it there rather than synthesising one here.

        `owner` is whatever the usage is attributed to -- a turn, a ticket, a user, a job. None sends
        it to the UNATTRIBUTED bucket, which is counted and reported, never dropped.

        Raises InputError for an undeclared counter name, a non-integer value, or a negative one:
        metered usage does not go down, and a negative almost always means a subtraction happened
        upstream that should not have.
        """
        if record_id is None:
            raise EmptyInput(
                "record_id must be the provider's own id for this unit of work; without one, "
                "repeated reports cannot be told apart from genuine additional usage"
            )
        try:
            seen_before = record_id in self._seen
        except TypeError:
            raise InputError(f"record_id must be hashable, got {type(record_id).__name__}") from None
        if seen_before:
            self._duplicates += 1
            return False

        unknown = sorted(set(counters) - set(self._counters))
        if unknown:
            raise InputError(
                f"undeclared counter(s): {', '.join(unknown)}; declared: {', '.join(self._counters)}"
            )
        for name, value in counters.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise InputError(f"counter {name!r} must be an integer, got {value!r}")
            if value < 0:
                raise InputError(f"counter {name!r} must not be negative, got {value}")

        key: Hashable = UNATTRIBUTED if owner is None else owner
        if owner is None:
            self._unattributed += 1

        self._seen.add(record_id)
        self._records += 1
        for name in self._counters:
            value = int(counters.get(name, 0))
            if value or key in self._totals[name]:
                self._totals[name][key] = self._totals[name].get(key, 0) + value
        return True

    def extend(self, records: Iterable[Mapping[str, Any]]) -> int:
        """Add many records of the form {"id": ..., "owner": ..., "counters": {...}}.

        Returns how many were counted; the rest were repeats. Convenience only -- it makes no
        decision `add` does not.
        """
        counted = 0
        for record in records:
            try:
                record_id, counters, owner = record["id"], record.get("counters", {}), record.get("owner")
            except (KeyError, TypeError, AttributeError):
                raise InputError(f"a record needs an id and counters, got {record!r}") from None
            if self.add(record_id, counters, owner):
                counted += 1
        return counted

    def result(self) -> Usage:
        """The totals so far, with the duplicate and unattributed counts beside them."""
        return Usage(
            counters={name: dict(owners) for name, owners in self._totals.items()},
            records=self._records,
            duplicates=self._duplicates,
            unattributed=self._unattributed,
        )
