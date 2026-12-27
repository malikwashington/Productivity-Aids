"""Name what a provider's prompt cache did on each call, and keep a ledger of it.

A cache miss fails nothing. It shows up on a bill or as wall-clock time, so it gets a
named outcome per call and a line in an append-only JSONL ledger.

`hit == 0` has two causes that need opposite responses, which is why there are four
outcomes rather than a hit/miss boolean:

  * the prefix changed: something volatile (a batch path, a count, an id, a dict
    re-serialized in a different key order) leaked into the stable half of the prompt.
    That is a prompt-assembly defect; every remaining call will miss, so stop the run.
  * the provider evicted it: the prefix is byte-identical and the provider did not have
    it (TTL, cache pressure, a best-effort policy). Nothing is wrong. Count it.

Collapsing both into "miss" hides a defect behind provider weather.

The expected prefix size is measured, not configured: it is the largest number of
cached tokens the run has seen served for a byte-identical prefix. That needs no
tokenizer and cannot drift away from the prompt it describes.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from decimal import Decimal, InvalidOperation

__all__ = ["HIT", "MISS_PREFIX_CHANGED", "MISS_EVICTED", "MISS_PARTIAL", "OUTCOMES",
           "HIT_TOLERANCE", "prefix_hash", "classify", "is_defect",
           "append", "read", "summarize"]

HIT = "HIT"
MISS_PREFIX_CHANGED = "MISS_PREFIX_CHANGED"
MISS_EVICTED = "MISS_EVICTED"
#: Served up to some block boundary, then diverged.
MISS_PARTIAL = "MISS_PARTIAL"

OUTCOMES = (HIT, MISS_PREFIX_CHANGED, MISS_EVICTED, MISS_PARTIAL)

#: Not 1.0: providers match on token blocks (commonly 64), so the last partial block of
#: a prefix legitimately falls outside the match.
HIT_TOLERANCE = 0.98


def prefix_hash(prefix: str) -> str:
    return hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:16]


def classify(*, expected: int | None, hit: int | None, canonical: str | None,
             observed: str, tolerance: float = HIT_TOLERANCE) -> str | None:
    """The outcome for one call, or None when the provider reported no cache figures
    and the prefix is unchanged (None means "not reported", not "nothing cached").

    `expected` is None until the run has seen a cache hit; until then any hit counts.
    The hash is checked before the token counts: a changed prefix fully explains a
    zero hit, and calling it an eviction sends the reader to the provider for a bug
    that is in the prompt assembly."""
    if canonical is not None and observed != canonical:
        return MISS_PREFIX_CHANGED
    if hit is None:
        return None
    if hit == 0:
        return MISS_EVICTED
    if expected is None or hit >= expected * tolerance:
        return HIT
    return MISS_PARTIAL


def is_defect(outcome: str | None) -> bool:
    """True only for a changed prefix. Eviction and partial matches are provider
    behaviour and advisory."""
    return outcome == MISS_PREFIX_CHANGED


def append(entry: dict, *, path: str, guard=None) -> None:
    """Append one call's record. A failed write prints a warning instead of raising:
    the call it describes has already been paid for, and losing its answer over a
    ledger line is the worse trade.

    `guard`, when given, is called with the path before anything is written (llmkit
    passes `fsio.assert_write_allowed`); an `OSError` from it is a failed write like any
    other. Without one the path is not checked. Check the path up front with the guard
    if a mis-aimed ledger should stop the run."""
    try:
        if guard is not None:
            guard(path)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError as exc:
        print(f"WARNING: cache ledger not written ({exc})", file=sys.stderr, flush=True)


def read(path: str) -> list:
    """Every line, in order; a missing file is []. A line that does not parse (say, a
    process killed mid-write) comes back as {"_malformed": True} so `summarize` can
    count it instead of the whole ledger becoming unreadable."""
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                out.append({"_malformed": True})
    return out


def summarize(entries: list) -> dict:
    """Roll ledger entries up by outcome, with a hit rate and the wasted prefill.

    `wasted_prefill_tokens` is the headline: prefix tokens recomputed on calls that
    should have hit. The first call of each `run` is left out of both it and the hit
    rate, because it cannot hit (it creates the cache) or, when an earlier run warmed
    the cache, its hit is not this run's doing. Waste is only counted once a run has an
    `expected` size, so it is a lower bound.

    When any entry carries `cost_usd` (a runner given prices), `cost_usd` is the exact
    USD total as a decimal string and `uncosted_calls` counts calls without a usable
    figure; if that is non-zero the total is a lower bound."""
    by_outcome: dict = {}
    seen_runs: set = set()
    calls = malformed = cacheable = hits = wasted = 0
    priced = uncosted = 0
    total_cost = Decimal(0)
    for e in entries:
        if e.get("_malformed"):
            malformed += 1
            continue
        calls += 1
        if "cost_usd" in e:
            priced += 1
            amount = _usd(e["cost_usd"])
            if amount is None:
                uncosted += 1
            else:
                total_cost += amount
        else:
            uncosted += 1
        outcome = e.get("outcome") or "UNREPORTED"
        by_outcome[outcome] = by_outcome.get(outcome, 0) + 1
        run = e.get("run")
        if run not in seen_runs:
            seen_runs.add(run)
            continue
        cacheable += 1
        hits += outcome == HIT
        expected, hit = e.get("expected") or 0, e.get("hit") or 0
        if expected > hit:
            wasted += expected - hit
    out = {"calls": calls, "cacheable_calls": cacheable, "malformed": malformed,
           "by_outcome": by_outcome,
           "hit_rate": hits / cacheable if cacheable else 0.0,
           "wasted_prefill_tokens": wasted}
    if priced:
        out["cost_usd"] = format(total_cost, "f")
        out["uncosted_calls"] = uncosted
    return out


def _usd(value) -> Decimal | None:
    # A hand-edited or truncated ledger can hold anything here; it is counted as
    # uncosted rather than failing the whole summary.
    if not isinstance(value, str):
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None
