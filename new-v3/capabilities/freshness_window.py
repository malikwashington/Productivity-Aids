"""Capability: decide whether a dataset is fresh enough to act on, where "still being written" and
"nothing there" are both answers of their own.

Design problem:
    A downstream job waits for upstream data to land, then runs. The check is "has anything under
    this prefix been modified recently", and there are four ways to get it wrong, all of which look
    like the job works.

    - **Nothing is there, and that reads as not-stale.** An empty prefix has no object older than the
      cutoff, so a check written as "no stale objects" passes on an empty directory. The job runs on
      nothing and succeeds. Absence has to be its own outcome, and it has to be a refusal.
    - **The newest object is still being written.** Object stores publish a part the moment it exists,
      so a file that appeared two seconds ago may be a third of a file. Acting on it produces a
      truncated load with no error anywhere -- the read succeeds, the row count is just wrong. A
      stability window fixes it: data that arrived too recently is not yet ready, which is a
      different answer from stale, and the right response is to wait rather than to fail.
    - **A fixed lookback instead of a cursor.** "Modified in the last 24 hours" re-triggers on the
      same delivery every run inside the window, and misses a delivery entirely if a run is late.
      When the caller keeps a cursor -- the timestamp of the last successful trigger -- that is the
      correct cutoff, and the lookback is only a fallback for the first run.
    - **An error reading the store reads as fresh.** Any check that returns a bare boolean and
      swallows exceptions returns the falsy default on error, and whether that default means "not
      fresh" is an accident of how it was written. It must fail closed by construction, and say so.

    So the outcome is not a boolean. It is one of five states -- ready, stale, not yet stable, empty,
    unreadable -- and the caller's action differs for each: proceed, alert, wait, alert differently,
    retry.

Shape:
    READY / STALE / UNSTABLE / EMPTY / UNREADABLE
    Freshness(state, newest, cutoff, reason)
      .ready / .should_wait / .should_alert
    assess(newest, *, now, cutoff=None, window=None, stability=0.0) -> Freshness
    resolve_alias(alias, aliases) -> str

Deliberately not:
    - It does not list, read or connect to anything. Hand it the newest modification time you found;
      finding it is store-specific and the decision is not.
    - It does not wait, sleep or retry. UNSTABLE says "come back"; how long to wait is the caller's
      schedule, and sleeping inside a check is how a scheduler ends up blocked.
    - It does not read a clock. `now` is injected, so the decision is testable and so one run uses one
      timestamp for every prefix it checks rather than drifting between them.
    - It does not advance the cursor. The caller advances it after the work succeeds, not after the
      check passes -- advancing on the check loses a delivery whenever the work then fails.

Evidence:
    Failure class 1 (a job that succeeds on data that was not there) and class 5. Drawn from a
    scheduler's upstream-data check that treats "no objects found at the prefix" as not fresh, holds a
    stability window because data "still being written" must not trigger a run, accepts a `since`
    cursor in place of the fixed lookback for since-last-run semantics, and returns not-fresh on any
    exception.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping, NamedTuple, Optional

__all__ = [
    "READY",
    "STALE",
    "UNSTABLE",
    "EMPTY",
    "UNREADABLE",
    "Freshness",
    "assess",
    "resolve_alias",
]

#: New data has landed and has settled. Proceed.
READY = "ready"
#: The newest data predates the cutoff. Nothing new arrived: alert, or wait for the next schedule.
STALE = "stale"
#: New data has landed but arrived too recently to trust. Come back; do not alert.
UNSTABLE = "unstable"
#: There is nothing at all. Never conflated with "nothing stale".
EMPTY = "empty"
#: The check could not be performed. Fails closed, and distinguishable so the caller can retry.
UNREADABLE = "unreadable"


class Freshness(NamedTuple):
    """The verdict, the evidence behind it, and a reason safe to log.

    `newest` and `cutoff` are carried so a log line can state both instead of just the conclusion --
    "stale" with no timestamps is the kind of alert people stop reading.
    """

    state: str
    newest: Optional[datetime]
    cutoff: Optional[datetime]
    reason: str

    @property
    def ready(self) -> bool:
        return self.state == READY

    @property
    def should_wait(self) -> bool:
        """UNSTABLE only: data is arriving, it just has not settled. Not a problem yet."""
        return self.state == UNSTABLE

    @property
    def should_alert(self) -> bool:
        """STALE, EMPTY or UNREADABLE: something a human may need to look at."""
        return self.state in (STALE, EMPTY, UNREADABLE)


def assess(
    newest: Optional[datetime],
    *,
    now: datetime,
    cutoff: Optional[datetime] = None,
    window: Optional[timedelta] = None,
    stability: float = 0.0,
) -> Freshness:
    """Judge freshness from the newest modification time found.

    `newest` is None when the prefix held nothing -- which returns EMPTY, never STALE and never READY.

    `cutoff` is the since-last-run cursor and takes precedence. `window` is the fallback lookback used
    only when no cursor exists, and the cutoff becomes `now - window`. Supply at least one; supplying
    neither is an error rather than an implicit "anything counts", because that silently makes every
    non-empty prefix fresh forever.

    `stability` is how many seconds data must have been settled for. Data newer than that returns
    UNSTABLE: it has landed, it is simply not safe to read yet. Zero disables the check, which is
    right for a store that publishes atomically and wrong for one that publishes parts.

    Raises ValueError for a naive datetime. Comparing a naive timestamp against an aware one raises
    at a random point later; comparing two naive ones in different zones is worse, because it does
    not.
    """
    if cutoff is None and window is None:
        raise ValueError(
            "supply a cutoff cursor or a window; with neither, every non-empty prefix is fresh "
            "forever and the check means nothing"
        )
    if stability < 0:
        raise ValueError(f"stability must not be negative, got {stability}")
    _require_aware(now, "now")

    if cutoff is not None:
        _require_aware(cutoff, "cutoff")
        edge = cutoff
    else:
        edge = now - window  # type: ignore[operator]

    if newest is None:
        return Freshness(
            state=EMPTY,
            newest=None,
            cutoff=edge,
            reason="no objects found under the prefix; absent is not the same as not stale",
        )
    _require_aware(newest, "newest")

    if newest <= edge:
        return Freshness(
            state=STALE,
            newest=newest,
            cutoff=edge,
            reason=f"newest data is from {newest.isoformat()}, cutoff was {edge.isoformat()}",
        )

    age = (now - newest).total_seconds()
    if stability and age < stability:
        return Freshness(
            state=UNSTABLE,
            newest=newest,
            cutoff=edge,
            reason=(
                f"data is still arriving: newest is {age:.0f}s old, "
                f"waiting for {stability:.0f}s of stability"
            ),
        )

    return Freshness(
        state=READY,
        newest=newest,
        cutoff=edge,
        reason=f"new data settled at {newest.isoformat()}",
    )


def unreadable(detail: str, *, cutoff: Optional[datetime] = None) -> Freshness:
    """The verdict for a check that could not be performed. Fails closed by construction.

    Call this in the caller's exception handler instead of returning a falsy default, so "the store
    was unreachable" is a state the caller can retry rather than a boolean that happens to be False.
    """
    return Freshness(state=UNREADABLE, newest=None, cutoff=cutoff, reason=detail)


def resolve_alias(alias: str, aliases: Mapping[str, str]) -> str:
    """Resolve a short name to a real target, or raise naming the valid ones.

    A tiny thing that earns its place: an unknown alias falling through as a literal target name
    produces a check against somewhere that does not exist, which then reports EMPTY -- an alerting
    path that looks like a data problem. Listing the valid keys in the error makes it a thirty-second
    fix instead.
    """
    if alias not in aliases:
        raise ValueError(
            f"unknown alias {alias!r}; valid: {', '.join(sorted(aliases)) or 'none declared'}"
        )
    return aliases[alias]


def _require_aware(value: Any, name: str) -> None:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(
            f"{name} must be timezone-aware; a naive timestamp compares wrongly against an aware one "
            "and silently wrongly against another naive one in a different zone"
        )
