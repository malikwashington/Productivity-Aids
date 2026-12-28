"""A dollar budget shared between processes, kept in an append-only JSONL ledger.

`LedgerSpend.reserve` takes the holder lock, reads what the ledger already commits, refuses a
call that could cross the limit, and writes a `kind: reserve` line holding the call's estimated
maximum cost. After the call, `settle` writes the call row carrying that `reserve_id`, or
`release` writes a `kind: release` line when the call failed. Every write that the budget reads
happens under the same lock, so two processes cannot both fit into the last of a budget.

Ledger lines (canonical JSON, keys sorted, one per line), the format llm-client has written:

    {"id", "kind": "reserve", "request_sha256", "reserve_usd", "ts"}
    {"id", "kind": "release", "ts"}
    {"cost_usd", "model", "provider", "request_sha256", "reserve_id"?, "ts", "usage"}   a call

A call row has no `kind`. Its `cost_usd` is a decimal string, or null when the cost is unknown;
older ledgers hold it as a number. What the budget counts (`ledger_committed`) is every known
call cost, plus the reserve of a budgeted call whose cost is unknown, plus every reserve neither
settled nor released (a call in flight, or one whose process died; see `release_reserve`).

A ledger line that is not JSON raises ValueError from every reader, and a reserve whose
`reserve_usd` cannot be read raises `budgets.run_budget.UnreadableLedger` (an `Unsatisfied`,
exit 1): spend that cannot be counted is not zero, so the budget refuses rather than reads
around it.
"""
from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, List, Optional

from budgets.run_budget import UnreadableLedger
from holder_lock.lock import HolderLock
from pricing import cost as _pricing

from .memory import _money

__all__ = ["BudgetRefused", "LedgerSpend", "budget_estimate", "ledger_total", "open_reserves",
           "ledger_committed", "ledger_lock", "release_reserve"]


class BudgetRefused(Exception):
    """The call could cross the budget, or could not be priced against it, so it is not sent."""


def budget_estimate(price: Optional[dict], *, prompt_bytes: int, max_tokens: int,
                    cache: bool = False) -> Decimal:
    """The amount to reserve for one call: pricing's `estimate_max`, an upper bound. A model
    with no price (`price` None), or a caching request whose entry has no `cache_write`, is
    refused: a budget cannot hold a call it cannot bound."""
    if price is None:
        raise BudgetRefused("a budget is set but the model has no price; refusing (fill in "
                            "the price table first)")
    est = _pricing.estimate_max(price, prompt_bytes=prompt_bytes, max_tokens=max_tokens,
                                cache=cache)
    if est is None:
        raise BudgetRefused("a budget is set but the request asks for prompt caching and the "
                            "price has no cache_write rate; refusing")
    return Decimal(est)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _amount(v) -> Optional[Decimal]:
    """A ledger amount (decimal string, or a number from older ledgers) as a Decimal."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _ledger_rows(path: Path) -> List[dict]:
    if not path or not Path(path).is_file():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def ledger_total(path: Path) -> Decimal:
    """Exact sum of the known cost of every call in the ledger. Reserves are not spend."""
    total = Decimal(0)
    for row in _ledger_rows(path):
        if "kind" not in row:
            c = _amount(row.get("cost_usd"))
            if c is not None:
                total += c
    return total


def _reserve_state(rows: List[dict]):
    """({id: reserve row}, settled ids, released ids)."""
    reserves = {r.get("id"): r for r in rows if r.get("kind") == "reserve"}
    settled = {r.get("reserve_id") for r in rows if "kind" not in r and r.get("reserve_id") in reserves}
    released = {r.get("id") for r in rows if r.get("kind") == "release"}
    return reserves, settled, released


def open_reserves(path: Path) -> List[dict]:
    """Reserves neither settled nor released: calls in flight, or left by a process that died."""
    reserves, settled, released = _reserve_state(_ledger_rows(path))
    return [r for k, r in reserves.items() if k not in settled and k not in released]


def ledger_committed(path: Path) -> Decimal:
    """What the budget counts: the cost of every finished call plus every reserve still open.
    A budgeted call whose cost came back unknown keeps its reserve as its cost (fail closed);
    so does a reserve whose process died before settling or releasing it (see `release_reserve`)."""
    rows = _ledger_rows(path)
    reserves, settled, released = _reserve_state(rows)
    held = {}
    for k, r in reserves.items():
        amount = _amount(r.get("reserve_usd"))
        if amount is None:
            raise UnreadableLedger(f"reserve {k!r} in {path} has an unreadable reserve_usd "
                                   f"{r.get('reserve_usd')!r}; refusing rather than counting it as 0")
        held[k] = amount
    spent = Decimal(0)
    for row in rows:
        if "kind" in row:
            continue
        rid, c = row.get("reserve_id"), _amount(row.get("cost_usd"))
        if c is not None:
            spent += c
        elif rid in held and rid not in released:
            spent += held[rid]
    return spent + sum((v for k, v in held.items() if k not in settled and k not in released), Decimal(0))


def ledger_lock(p: Path, timeout: float = 10.0) -> HolderLock:
    """The holder lock that serialises budget reserves and settles on one ledger."""
    return HolderLock(Path(p).with_name(Path(p).name + ".lock"), timeout=timeout)


def _write_line(p: Path, row: dict):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(canonical(row) + "\n")


def _age(ts: Any) -> str:
    try:
        t = dt.datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return "age unknown"
    return f"age {int((dt.datetime.now(dt.timezone.utc) - t).total_seconds())}s"


def _open_reserve(path: Path, rid: str) -> dict:
    """The reserve row `rid`, or ValueError when it is unknown, settled or released."""
    reserves, settled, released = _reserve_state(_ledger_rows(path))
    if rid not in reserves:
        raise ValueError(f"no reserve {rid!r} in {path}")
    if rid in settled:
        raise ValueError(f"reserve {rid} is already settled; nothing to release")
    if rid in released:
        raise ValueError(f"reserve {rid} is already released")
    return reserves[rid]


def release_reserve(path: Path, rid: str, apply: bool) -> str:
    """Close an open reserve, such as one a crashed process left. Previews unless `apply`.
    Raises ValueError for an unknown, settled or released id."""
    def check():
        return _open_reserve(path, rid)
    r = check()
    line = f"reserve {rid} ${_amount(r.get('reserve_usd')) or 0} ({_age(r.get('ts'))})"
    if not apply:
        return f"would release {line} (preview; add --apply)"
    with ledger_lock(path):
        check()                                   # re-check under the lock
        _write_line(Path(path), {"ts": _now(), "kind": "release", "id": rid})
    return f"released {line}"


class LedgerSpend:
    """A budget of `limit_usd` dollars over the ledger at `path`, safe across processes."""

    def __init__(self, path: Path, limit_usd: str, *, lock_timeout: float = 10.0):
        self.path = Path(path)
        self.limit = _money(limit_usd)
        self.lock_timeout = lock_timeout

    def _lock(self) -> HolderLock:
        return ledger_lock(self.path, timeout=self.lock_timeout)

    def reserve(self, estimate: Decimal, *, request_sha256: str) -> str:
        """Hold `estimate` (the call's maximum cost) in the ledger; the reserve id to settle or
        release. Raises BudgetRefused when what is spent or reserved plus `estimate` would pass
        the limit, and TimeoutError when the lock is not free within `lock_timeout`."""
        est = _money(estimate)
        with self._lock():
            committed = ledger_committed(self.path)
            if committed + est > self.limit:
                raise BudgetRefused(f"budget ${self.limit:.4f}: spent or reserved ${committed:.6f}, this call "
                                    f"may cost up to ${est:.6f}; refusing the call")
            rid = uuid.uuid4().hex
            _write_line(self.path, {"ts": _now(), "kind": "reserve", "id": rid,
                                    "request_sha256": request_sha256, "reserve_usd": str(est)})
        return rid

    def release(self, reserve_id: str) -> None:
        """Close a reserve whose call failed, so its amount no longer counts. Raises ValueError
        for an unknown, settled or released reserve: releasing a settled one would drop a call
        settled at unknown cost from the budget."""
        with self._lock():
            _open_reserve(self.path, reserve_id)
            _write_line(self.path, {"ts": _now(), "kind": "release", "id": reserve_id})

    def settle(self, reserve_id: str, row: dict) -> None:
        """Write the finished call's row with `reserve_id`. A `cost_usd` of None keeps the
        reserve as the call's cost. Raises ValueError for a released reserve, whose amount no
        longer counts, so an unknown cost settled against it would be free."""
        if "kind" in row:
            raise ValueError("a call row has no 'kind'; the ledger would read it as a reserve or release")
        with self._lock():
            if reserve_id in _reserve_state(_ledger_rows(self.path))[2]:
                raise ValueError(f"reserve {reserve_id} is already released; settle the call before "
                                 "releasing, or record it without a reserve")
            _write_line(self.path, dict(row, reserve_id=reserve_id))
