"""Serve, serve-stale, or refuse -- from two windows, with a clock fault its own answer.

Capability
    Decide whether data may be served from its age, using a refresh window and a
    maximum-staleness window, where a future timestamp is a clock fault, nothing
    ever read refuses, and an incomplete scan cannot vouch.  Plus a rule aligning
    a readiness marker's expiry to the data it vouches for.

Design problem
    One freshness window cannot express the decision anybody actually makes.
    With a single threshold, data is either fresh or an error -- so the threshold
    gets set to whatever avoids pages, which is far past the point where the data
    stopped being useful.  Two windows express it properly: refresh past the
    first, and refuse past the second.

    Three failures hide inside a naive age check:

      * a future timestamp reads as *extremely* fresh.  A clock skew or a
        timezone error therefore produces the most confident possible pass, and
        it is the one case where the data's actual age is unknown.
      * nothing ever read reads as age zero, or as missing, depending on how the
        absent timestamp is handled -- and one of those serves.
      * a scan that did not complete reads as "nothing new", which is correct
        only if the scan finished.  A budget spent, an unreadable payload, or a
        read that did not reach back to the previous mark all mean the same
        thing: this pass cannot vouch for the data's currency either way.

    The marker rule is the fourth: a readiness marker with its own expiry will
    outlive the data it vouches for unless its lifetime is the data's lifetime
    minus however long the data has already lived.

Shape
    Windows(refresh_seconds, max_stale_seconds)
    assess(last_read_at, *, windows, now, scan_complete=True) -> Assessment
    marker_ttl(data_ttl, elapsed, *, floor=0) -> float

    States: FRESH, STALE_OK, REFUSE, CANNOT_VOUCH, CLOCK_FAULT.

Deliberately not
    Does not fetch, refresh, or serve.  Does not sample a clock.  Does not treat
    a future timestamp as fresh.  Does not let an incomplete scan answer either
    way.

Evidence
    Failure class 1 (silent wrong result) and class 2.  Observed where a
    single-window check read a future timestamp as fresh, and where a readiness
    marker outlived the first data key it vouched for.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

FRESH = "fresh"
STALE_OK = "stale-ok"
REFUSE = "refuse"
CANNOT_VOUCH = "cannot-vouch"
CLOCK_FAULT = "clock-fault"


class Windows(NamedTuple):
    refresh_seconds: float
    max_stale_seconds: float


class Assessment(NamedTuple):
    state: str
    age_seconds: Optional[float]
    reason: str

    @property
    def may_serve(self) -> bool:
        return self.state in (FRESH, STALE_OK)

    @property
    def should_refresh(self) -> bool:
        return self.state in (STALE_OK, REFUSE)


def validate(windows: Windows) -> None:
    """Raise on windows that collapse into a single threshold."""
    if windows.refresh_seconds <= 0:
        raise ValueError("the refresh window must be positive")
    if windows.max_stale_seconds <= windows.refresh_seconds:
        raise ValueError(
            "the maximum-staleness window (%r) must exceed the refresh window (%r); "
            "equal windows are a single threshold, which gets set to whatever avoids "
            "pages" % (windows.max_stale_seconds, windows.refresh_seconds)
        )


def assess(
    last_read_at: Optional[float],
    *,
    windows: Windows,
    now: float,
    scan_complete: bool = True,
    incomplete_reason: str = "",
) -> Assessment:
    """Decide whether the data may be served.

    ``last_read_at=None`` means nothing has ever been read, which refuses: age
    zero and age unknown are not the same, and only one of them serves.
    """
    validate(windows)

    if not scan_complete:
        return Assessment(
            CANNOT_VOUCH,
            None,
            "the scan did not complete (%s); 'nothing new' is only true of a scan "
            "that finished" % (incomplete_reason or "no reason given"),
        )

    if last_read_at is None:
        return Assessment(
            REFUSE,
            None,
            "nothing has ever been read; an unknown age is not a zero age",
        )

    age = now - last_read_at

    if age < 0:
        return Assessment(
            CLOCK_FAULT,
            age,
            "the recorded time is %.0fs in the future; that is a clock fault, and it "
            "is the one case where the real age is unknown -- not the freshest "
            "possible reading" % (-age),
        )

    if age <= windows.refresh_seconds:
        return Assessment(FRESH, age, "read %.0fs ago, within the refresh window" % age)

    if age <= windows.max_stale_seconds:
        return Assessment(
            STALE_OK,
            age,
            "read %.0fs ago, past the %.0fs refresh window and within the %.0fs "
            "staleness limit: serve and refresh"
            % (age, windows.refresh_seconds, windows.max_stale_seconds),
        )

    return Assessment(
        REFUSE,
        age,
        "read %.0fs ago, past the %.0fs staleness limit"
        % (age, windows.max_stale_seconds),
    )


def marker_ttl(data_ttl: float, elapsed: float, *, floor: float = 0.0) -> float:
    """The lifetime a readiness marker may have, given the data's remaining life.

    A marker whose lifetime is set independently will outlive the first data key
    it vouches for.  Its lifetime is the data's, less however long the data has
    already lived, floored so it is never negative.
    """
    if data_ttl <= 0:
        raise ValueError("the data lifetime must be positive")
    if elapsed < 0:
        raise ValueError("elapsed time must not be negative")
    if floor < 0:
        raise ValueError("the floor must not be negative")
    return max(floor, data_ttl - elapsed)
