"""Capability: knowledge that reports its own age, so a fact nobody has rechecked stops being quoted
as current.

Design problem:
    Some facts are true when written and decay silently: an owner, an endpoint, a quota, a runbook step,
    a dependency version, "this service is retired". Nothing about a stored fact distinguishes one
    verified yesterday from one verified three years ago, so both are quoted with the same confidence --
    and the older one is more likely to be quoted, because it has had longer to be linked from
    elsewhere.

    Three reasons the usual fixes do not work:

    - **A "last updated" timestamp measures the wrong thing.** It moves when a typo is fixed, so a
      document edited for formatting looks freshly verified. What matters is when someone last confirmed
      the *claim*, which is a different event and has to be recorded as one.
    - **A review cycle applied uniformly is ignored.** Everything is marked for annual review, so the
      annual review is a batch of four hundred items, which is triaged rather than done. Decay rates
      genuinely differ -- an owner changes more often than a data model -- and a per-fact interval is the
      only version anyone acts on.
    - **Staleness with no consequence is a label.** If a stale fact still reads as a fact, the label is
      decoration. The useful behaviour is that a stale fact is still *available* but no longer
      *assertable*: it can be read with its age attached, and it cannot be quoted as current without
      somebody reconfirming it.

    So each fact carries when it was last confirmed, by whom, and how long that confirmation is good
    for -- and reading it gives back a state rather than a bare value, so the caller cannot accidentally
    treat a decayed fact as a current one.

Shape:
    FRESH / DUE / STALE / UNVERIFIED
    Pin(value, confirmed_at, by, good_for_days)
    Aged(state, value, age_days, reason)
      .assertable
    age(pin, *, today) -> Aged
    audit(pins, *, today, warn_days=14) -> list[tuple[str, Aged]]

Deliberately not:
    - It does not store or fetch facts. The store is the caller's.
    - It does not reconfirm, and it cannot: confirming a fact is an act of checking the world.
    - It does not delete a stale fact. A stale fact with its age attached is far more useful than an
      absent one -- it is a starting point and a name to ask.
    - It does not read a clock. `today` is injected so a report and a test agree.

Evidence:
    Failure class 2 (a bound that stops binding) and class 5. Drawn from a survey listing "knowledge that
    decays with no signal" as a defect in its own right, beside "age is the wrong proxy for in-use" and
    "a re-assessment that forgets the prior verdict, and a dismissal that never expires".
"""
from __future__ import annotations

import datetime as _dt
from typing import Any, Iterable, List, Mapping, NamedTuple, Optional, Tuple

__all__ = ["FRESH", "DUE", "STALE", "UNVERIFIED", "Pin", "Aged", "age", "audit"]

#: Confirmed recently enough to quote.
FRESH = "fresh"
#: Still inside its window, and close enough to the edge to be worth scheduling. Still assertable.
DUE = "due"
#: Past its window. Readable with its age attached; not assertable as current.
STALE = "stale"
#: Never confirmed by anyone. Not the same as stale -- there is no previous confirmation to lean on.
UNVERIFIED = "unverified"


class Pin(NamedTuple):
    """A fact and the evidence of when it was last checked.

    `confirmed_at` is when someone last confirmed the *claim*, not when the document was last edited --
    a formatting fix must not make a fact look freshly verified.

    `good_for_days` is per fact. A uniform review cycle produces a batch nobody does; an owner decays
    faster than a data model, and saying so is what makes the resulting list short enough to act on.
    """

    value: Any
    confirmed_at: Optional[_dt.date] = None
    by: str = ""
    good_for_days: int = 180


class Aged(NamedTuple):
    """A fact with its standing attached, so a caller cannot read it as current by accident."""

    state: str
    value: Any
    age_days: Optional[int]
    reason: str

    @property
    def assertable(self) -> bool:
        """Whether this may be quoted as current. FRESH and DUE only.

        A stale fact is still readable -- `value` is right there -- but reading it is a deliberate act
        with the age in hand, which is the distinction that makes the state worth having.
        """
        return self.state in (FRESH, DUE)


def age(pin: Pin, *, today: _dt.date, warn_days: int = 14) -> Aged:
    """This fact's standing as of `today`.

    `warn_days` is how close to the edge counts as DUE -- still assertable, and worth scheduling. The
    gap between DUE and STALE is what lets a review happen before the fact stops being usable, rather
    than after.

    Raises ValueError for a non-positive `good_for_days`, since a window of zero makes everything
    instantly stale and a negative one is meaningless.
    """
    if pin.good_for_days <= 0:
        raise ValueError(
            f"good_for_days must be positive, got {pin.good_for_days}; a window of zero makes every "
            "fact instantly stale, which is the same as having no mechanism"
        )
    if warn_days < 0:
        raise ValueError(f"warn_days must not be negative, got {warn_days}")

    if pin.confirmed_at is None:
        return Aged(
            state=UNVERIFIED,
            value=pin.value,
            age_days=None,
            reason="nobody has confirmed this; there is no previous confirmation to lean on",
        )
    if pin.confirmed_at > today:
        return Aged(
            state=UNVERIFIED,
            value=pin.value,
            age_days=None,
            reason=f"confirmed_at {pin.confirmed_at.isoformat()} is in the future; the age is unusable",
        )

    days = (today - pin.confirmed_at).days
    who = f" by {pin.by}" if pin.by else ""

    if days > pin.good_for_days:
        return Aged(
            state=STALE,
            value=pin.value,
            age_days=days,
            reason=(
                f"confirmed {days} days ago{who}, good for {pin.good_for_days}; readable with its age, "
                "not quotable as current"
            ),
        )
    if days >= pin.good_for_days - warn_days:
        return Aged(
            state=DUE,
            value=pin.value,
            age_days=days,
            reason=f"confirmed {days} days ago{who}; due for reconfirmation within {warn_days} days",
        )
    return Aged(
        state=FRESH,
        value=pin.value,
        age_days=days,
        reason=f"confirmed {days} days ago{who}",
    )


def audit(
    pins: Mapping[str, Pin],
    *,
    today: _dt.date,
    warn_days: int = 14,
) -> List[Tuple[str, Aged]]:
    """Every fact that is not FRESH, sorted by name.

    Only the non-fresh, because the whole point is a list short enough to act on -- a report of four
    hundred items including the healthy ones is the uniform review cycle again.
    """
    return sorted(
        (
            (name, aged)
            for name, pin in pins.items()
            if (aged := age(pin, today=today, warn_days=warn_days)).state != FRESH
        ),
        key=lambda pair: pair[0],
    )


def unassertable(pins: Mapping[str, Pin], *, today: _dt.date) -> List[str]:
    """Names that may no longer be quoted as current: STALE or UNVERIFIED."""
    return sorted(
        name for name, pin in pins.items() if not age(pin, today=today).assertable
    )
