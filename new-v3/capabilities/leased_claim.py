"""Capability: resolve a refused first-seen claim into acquired / duplicate / busy -- and never
into "duplicate" on a guess.

Design problem:
    Exactly-once delivery does not exist, so a handler that must not repeat its side effect claims a
    key first: a conditional write that succeeds for the first caller inside a window and is refused
    for the rest. The subtle part is not the write. It is reading the refusal.

    A refusal has three causes that a naive handler collapses into one. The work for this key is
    *finished*, so this delivery is a duplicate and must be dropped. Another worker holds a *live
    lease* and is doing the work right now, so this delivery must come back later -- dropping it
    races the other worker and loses the event if that worker dies. Or the store refused without
    telling us what the existing row says, so we know nothing at all.

    The asymmetry is what makes this worth encoding: "duplicate" discards an event permanently and
    "busy" costs one redelivery. Those errors are not comparable, so the unknown case must resolve
    to busy. Any handler that defaults a refusal to duplicate silently drops events under exactly the
    conditions -- contention, store throttling, partial failure -- where it matters most.

    A lease also needs the right length, and both bounds are easy to get wrong in a way nothing
    detects. Shorter than the worker's own maximum runtime and a live worker is declared dead and
    taken over, running the side effect twice. As long as the redelivery window or longer and a
    killed worker's lease is still live when its own retry arrives, so the retry reads busy, bounces,
    and eventually dies in a dead-letter queue while the work was never done. The lease must sit
    strictly between the two.

Shape:
    ACQUIRED / DUPLICATE / BUSY   -- the three outcomes
    IN_PROGRESS / DONE            -- the two claim states written into the row
    classify_refusal(prior, *, owner, state_key="claim_state", owner_key="claim_owner") -> str
    lease_seconds(remaining_seconds=None, *, margin=5, default=125, redelivery_after=None) -> int

    `prior` is the existing row the store returned with its refusal, normalised to a plain mapping,
    or None when the store refused without returning it.

Deliberately not:
    - It does not write, read or know a store. The conditional put, its condition expression and its
      "return the row that caused the refusal" flag are vendor-specific; the classification is not.
    - It does not retry, sleep or back off. BUSY is a fact about the row, not a schedule; the queue
      or the caller owns redelivery timing.
    - It does not make the handler idempotent. A worker killed after its side effect and before it
      marks the claim DONE will repeat that side effect on the retry. The claim bounds duplication,
      it does not eliminate it, and a capability that implied otherwise would be a lie.
    - It does not generate owner tokens or keys. Both are the caller's, and a key derived from the
      wrong fields is a correctness problem this cannot see.

Evidence:
    Failure class 1 (a silent wrong result -- an event dropped as a duplicate that was never
    handled). Drawn from a leased-claim table in front of a fan-out event bus, where a refusal that
    does not carry the prior row resolves to busy with the comment that "duplicate could lose the
    event", and the lease default is the longest handler timeout plus a margin, chosen to stay under
    the queue's visibility timeout.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional

__all__ = [
    "ACQUIRED",
    "DUPLICATE",
    "BUSY",
    "IN_PROGRESS",
    "DONE",
    "classify_refusal",
    "lease_seconds",
]

#: The claim was taken; do the work, then mark it DONE.
ACQUIRED = "acquired"
#: The work for this key is finished inside the window; drop this delivery.
DUPLICATE = "duplicate"
#: Someone else holds the claim, or nothing is known about it; come back later, do not drop.
BUSY = "busy"

IN_PROGRESS = "IN_PROGRESS"
DONE = "DONE"


def classify_refusal(
    prior: Optional[Mapping[str, Any]],
    *,
    owner: str,
    state_key: str = "claim_state",
    owner_key: str = "claim_owner",
) -> str:
    """Turn the row behind a refused claim into ACQUIRED, DUPLICATE or BUSY.

        prior is None            -> BUSY. The store refused but did not say what is there. Nothing is
                                    known, and the only safe unknown is the one that costs a retry.
        IN_PROGRESS, our owner   -> ACQUIRED. An earlier attempt of this same write landed and its
                                    acknowledgement was lost; the claim is already ours.
        DONE, or no state at all -> DUPLICATE. The work finished. A row with no state was written by
                                    a version of the handler that predates leases, and that version
                                    only ever wrote a row after completing.
        IN_PROGRESS, other owner -> BUSY. A live claim. Redeliver; do not race it and do not drop it.

    `owner` must be a non-empty token unique to this attempt, because the ACQUIRED branch turns on
    it: an empty or shared owner would let one worker adopt another's in-progress claim.
    """
    if not owner:
        raise ValueError("owner must be a non-empty token unique to this attempt")

    if prior is None:
        return BUSY

    state = prior.get(state_key)
    if state == IN_PROGRESS:
        return ACQUIRED if prior.get(owner_key) == owner else BUSY
    if state in (None, DONE):
        return DUPLICATE
    return BUSY


def lease_seconds(
    remaining_seconds: Optional[float] = None,
    *,
    margin: int = 5,
    default: int = 125,
    redelivery_after: Optional[int] = None,
) -> int:
    """How long to hold the claim: the time this attempt can still run, rounded up, plus a margin.

    `remaining_seconds` is what the runtime reports it has left (a serverless remaining-time call, a
    deadline minus now). None means there is no such signal, and `default` is used -- which must
    itself be at least the longest runtime this handler is configured to allow, or a slow-but-alive
    worker gets taken over.

    `redelivery_after` is the window after which an unacknowledged message comes back (a queue
    visibility timeout, a broker redelivery delay). When given, the lease must be strictly shorter,
    so that a killed worker's lease has expired by the time its own retry arrives. A lease that
    reaches or exceeds that window makes the retry read BUSY, bounce, and exhaust its attempts while
    the work has never been done -- so this raises rather than returning a value that deadlocks.
    """
    if margin < 0:
        raise ValueError(f"margin must not be negative, got {margin}")
    if default < 1:
        raise ValueError(f"default must be at least 1 second, got {default}")

    if remaining_seconds is None:
        lease = int(default)
    else:
        if remaining_seconds < 0:
            raise ValueError(f"remaining_seconds must not be negative, got {remaining_seconds}")
        lease = math.ceil(remaining_seconds) + int(margin)

    if redelivery_after is not None and lease >= redelivery_after:
        raise ValueError(
            f"lease of {lease}s is not shorter than the {redelivery_after}s redelivery window; a "
            "killed worker would still hold its own claim when the retry arrives, so the work would "
            "never be done"
        )
    return lease
